using Ingest.Api.Postings;
using Microsoft.Extensions.Logging.Abstractions;

namespace Ingest.Tests;

public class PendingRepublisherTests
{
    private static readonly DateTimeOffset Now = new(2026, 10, 28, 12, 0, 0, TimeSpan.Zero);

    private readonly InMemoryPostingRepository _repository = new();
    private readonly FakePublisher _publisher = new();

    private PendingRepublisher CreateRepublisher() =>
        new(_repository, _publisher, new FixedTimeProvider(Now), NullLogger<PendingRepublisher>.Instance);

    private Posting Seed(string status, TimeSpan age)
    {
        var at = Now.UtcDateTime - age;
        var posting = new Posting
        {
            Id = Guid.NewGuid(),
            CleanText = "text",
            ContentHash = Guid.NewGuid().ToString("N"),
            Status = status,
            CreatedAt = at,
            UpdatedAt = at,
        };
        _repository.Seed(posting);
        return posting;
    }

    [Fact]
    public async Task OldPendingRows_ArePublishedAndQueued()
    {
        var old = Seed(PostingStatus.Pending, TimeSpan.FromSeconds(45));

        var count = await CreateRepublisher().RunOnceAsync(CancellationToken.None);

        Assert.Equal(1, count);
        Assert.Equal(old.Id, Assert.Single(_publisher.Published));
        Assert.Equal(PostingStatus.Queued, old.Status);
    }

    [Fact]
    public async Task NewPendingAndNonPendingRows_AreLeftAlone()
    {
        var fresh = Seed(PostingStatus.Pending, TimeSpan.FromSeconds(10));
        var done = Seed(PostingStatus.Done, TimeSpan.FromMinutes(5));

        var count = await CreateRepublisher().RunOnceAsync(CancellationToken.None);

        Assert.Equal(0, count);
        Assert.Empty(_publisher.Published);
        Assert.Equal(PostingStatus.Pending, fresh.Status);
        Assert.Equal(PostingStatus.Done, done.Status);
    }

    [Fact]
    public async Task PublishFailure_LeavesRowPending()
    {
        var old = Seed(PostingStatus.Pending, TimeSpan.FromMinutes(2));
        _publisher.Throws = true;

        var count = await CreateRepublisher().RunOnceAsync(CancellationToken.None);

        Assert.Equal(0, count);
        Assert.Equal(PostingStatus.Pending, old.Status);
    }
}
