namespace Ingest.Api.Postings;

public sealed class PendingRepublisher : BackgroundService
{
    public static readonly TimeSpan Interval = TimeSpan.FromSeconds(30);
    public static readonly TimeSpan MinPendingAge = TimeSpan.FromSeconds(30);
    private const int BatchSize = 100;

    private readonly IPostingRepository _repository;
    private readonly IPostingPublisher _publisher;
    private readonly TimeProvider _time;
    private readonly ILogger<PendingRepublisher> _logger;

    public PendingRepublisher(
        IPostingRepository repository,
        IPostingPublisher publisher,
        TimeProvider time,
        ILogger<PendingRepublisher> logger)
    {
        _repository = repository;
        _publisher = publisher;
        _time = time;
        _logger = logger;
    }

    public async Task<int> RunOnceAsync(CancellationToken ct)
    {
        var cutoff = _time.GetUtcNow().UtcDateTime - MinPendingAge;
        var ids = await _repository.GetPendingOlderThanAsync(cutoff, BatchSize, ct);
        var republished = 0;
        foreach (var id in ids)
        {
            try
            {
                await _publisher.PublishAsync(id, ct);
            }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {
                _logger.LogError(ex, "Posting {Outcome} {PostingId}", "republish_failed", id);
                break;
            }
            await _repository.MarkQueuedAsync(id, ct);
            _logger.LogInformation("Posting {Outcome} {PostingId}", "republished", id);
            republished++;
        }
        return republished;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(Interval, _time);
        while (await timer.WaitForNextTickAsync(stoppingToken))
        {
            try
            {
                await RunOnceAsync(stoppingToken);
            }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {
                _logger.LogError(ex, "Pending republish sweep failed");
            }
        }
    }
}
