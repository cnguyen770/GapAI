using Dapper;
using Npgsql;

namespace Ingest.Api.Postings;

public sealed class PostgresPostingRepository : IPostingRepository
{
    private const string SelectColumns =
        "id, source_url, raw_html, clean_text, content_hash, status, error, created_at, updated_at";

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

    public async Task<bool> TryInsertAsync(Posting posting, CancellationToken ct)
    {
        await using var conn = await _dataSource.OpenConnectionAsync(ct);
        var rows = await conn.ExecuteAsync(new CommandDefinition(
            """
            INSERT INTO postings (id, source_url, raw_html, clean_text, content_hash, status)
            VALUES (@Id, @SourceUrl, @RawHtml, @CleanText, @ContentHash, @Status)
            ON CONFLICT (content_hash) DO NOTHING
            """,
            posting,
            cancellationToken: ct));
        return rows == 1;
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
