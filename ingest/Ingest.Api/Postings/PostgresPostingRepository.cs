using Dapper;
using Npgsql;

namespace Ingest.Api.Postings;

public sealed class PostgresPostingRepository : IPostingRepository
{
    private const string SelectColumns =
        "id, source_url, raw_html, clean_text, content_hash, company, title, external_id, " +
        "status, error, created_at, updated_at";

    private const string ExternalIdConstraint = "uq_postings_external_id";

    private readonly NpgsqlDataSource _dataSource;

    static PostgresPostingRepository()
    {
        DefaultTypeMap.MatchNamesWithUnderscores = true;
    }

    public PostgresPostingRepository(NpgsqlDataSource dataSource)
    {
        _dataSource = dataSource;
    }

    public async Task<Posting?> GetByIdAsync(Guid id, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        return await conn.QuerySingleOrDefaultAsync<Posting>(new CommandDefinition(
            $"SELECT {SelectColumns} FROM postings WHERE id = @id",
            new { id },
            cancellationToken: ct));
    }

    public async Task<Posting?> GetByHashAsync(string contentHash, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        return await conn.QuerySingleOrDefaultAsync<Posting>(new CommandDefinition(
            $"SELECT {SelectColumns} FROM postings WHERE content_hash = @contentHash",
            new { contentHash },
            cancellationToken: ct));
    }

    public async Task<Posting?> GetByExternalIdAsync(string externalId, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        return await conn.QuerySingleOrDefaultAsync<Posting>(new CommandDefinition(
            $"SELECT {SelectColumns} FROM postings WHERE external_id = @externalId",
            new { externalId },
            cancellationToken: ct));
    }

    public async Task<bool> TryInsertAsync(Posting posting, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        try
        {
            var rows = await conn.ExecuteAsync(new CommandDefinition(
                """
                INSERT INTO postings
                    (id, source_url, raw_html, clean_text, content_hash, company, title, external_id, status)
                VALUES
                    (@Id, @SourceUrl, @RawHtml, @CleanText, @ContentHash, @Company, @Title, @ExternalId, @Status)
                ON CONFLICT (content_hash) DO NOTHING
                """,
                posting,
                cancellationToken: ct));
            return rows == 1;
        }
        catch (PostgresException ex) when (ex.SqlState == PostgresErrorCodes.UniqueViolation
                                           && ex.ConstraintName == ExternalIdConstraint)
        {
            throw new ExternalIdConflictException(posting.ExternalId!);
        }
    }

    public async Task FillMissingMetadataAsync(
        Guid id, string? company, string? title, string? externalId, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        try
        {
            await conn.ExecuteAsync(new CommandDefinition(
                """
                UPDATE postings
                SET company = COALESCE(company, @company),
                    title = COALESCE(title, @title),
                    external_id = COALESCE(external_id, @externalId),
                    updated_at = now()
                WHERE id = @id
                  AND ((company IS NULL AND @company IS NOT NULL)
                    OR (title IS NULL AND @title IS NOT NULL)
                    OR (external_id IS NULL AND @externalId IS NOT NULL))
                """,
                new { id, company, title, externalId },
                cancellationToken: ct));
        }
        catch (PostgresException ex) when (ex.SqlState == PostgresErrorCodes.UniqueViolation
                                           && ex.ConstraintName == ExternalIdConstraint)
        {
            throw new ExternalIdConflictException(externalId!);
        }
    }

    public async Task MarkQueuedAsync(Guid id, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        await conn.ExecuteAsync(new CommandDefinition(
            "UPDATE postings SET status = 'queued', updated_at = now() WHERE id = @id AND status = 'pending'",
            new { id },
            cancellationToken: ct));
    }

    public async Task<IReadOnlyList<Guid>> GetPendingOlderThanAsync(DateTime cutoffUtc, int limit, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        var ids = await conn.QueryAsync<Guid>(new CommandDefinition(
            """
            SELECT id FROM postings
            WHERE status = 'pending' AND updated_at < @cutoffUtc
            ORDER BY updated_at
            LIMIT @limit
            """,
            new { cutoffUtc, limit },
            cancellationToken: ct));
        return ids.AsList();
    }

    public async Task PingAsync(CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        await conn.ExecuteScalarAsync<int>(new CommandDefinition("SELECT 1", cancellationToken: ct));
    }
}
