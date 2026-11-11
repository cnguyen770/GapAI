using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Ingest.Api.Fetching;
using Ingest.Api.Postings;

namespace Ingest.Tests;

public class EndpointTests : IDisposable
{
    private static readonly string LongText = string.Join(
        "\n",
        Enumerable.Range(1, 10).Select(i => $"Requirement {i}: experience with C#, Postgres and Redis."));

    private readonly IngestApiFactory _factory = new();
    private readonly HttpClient _client;

    public EndpointTests()
    {
        _client = _factory.CreateClient();
    }

    public void Dispose()
    {
        _client.Dispose();
        _factory.Dispose();
    }

    [Fact]
    public async Task Post_WithNeitherField_Returns400()
    {
        var response = await _client.PostAsJsonAsync("/postings", new { });

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
    }

    [Fact]
    public async Task Post_WithBothFields_Returns400()
    {
        var response = await _client.PostAsJsonAsync("/postings", new { url = "https://jobs.example.com/1", text = LongText });

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
    }

    [Fact]
    public async Task Post_WithShortText_Returns422()
    {
        var response = await _client.PostAsJsonAsync("/postings", new { text = "Too short." });

        Assert.Equal(HttpStatusCode.UnprocessableEntity, response.StatusCode);
        Assert.Empty(_factory.Repository.All);
    }

    [Fact]
    public async Task Post_WithNewText_Returns202AndQueues()
    {
        var response = await _client.PostAsJsonAsync("/postings", new { text = LongText });

        Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
        var body = await ReadJsonAsync(response);
        var id = body.GetProperty("id").GetGuid();
        Assert.Equal("queued", body.GetProperty("status").GetString());
        Assert.False(body.GetProperty("duplicate").GetBoolean());
        Assert.Equal($"/postings/{id}/status", response.Headers.Location?.ToString());
        Assert.Contains(id, _factory.Publisher.Published);
        Assert.Equal(PostingStatus.Queued, _factory.Repository.All.Single().Status);
    }

    [Fact]
    public async Task Post_SameTextTwice_ReturnsDuplicate()
    {
        var first = await ReadJsonAsync(await _client.PostAsJsonAsync("/postings", new { text = LongText }));
        var response = await _client.PostAsJsonAsync("/postings", new { text = "  " + LongText.ToUpperInvariant() + "\n\n" });

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var body = await ReadJsonAsync(response);
        Assert.True(body.GetProperty("duplicate").GetBoolean());
        Assert.Equal(first.GetProperty("id").GetGuid(), body.GetProperty("id").GetGuid());
        Assert.Single(_factory.Repository.All);
    }

    [Fact]
    public async Task Post_WhenPublisherThrows_Returns202Pending()
    {
        _factory.Publisher.Throws = true;

        var response = await _client.PostAsJsonAsync("/postings", new { text = LongText });

        Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
        var body = await ReadJsonAsync(response);
        Assert.Equal("pending", body.GetProperty("status").GetString());
        Assert.Equal(PostingStatus.Pending, _factory.Repository.All.Single().Status);
    }

    [Fact]
    public async Task Post_WithUrl_CleansFetchedHtml()
    {
        var html = $"<html><body><nav>Menu</nav><p>{LongText.Replace("\n", "</p><p>")}</p><script>x()</script></body></html>";
        _factory.Fetcher.Pages["https://jobs.example.com/1"] = new FetchedPage(html, "text/html");

        var response = await _client.PostAsJsonAsync("/postings", new { url = "https://jobs.example.com/1" });

        Assert.Equal(HttpStatusCode.Accepted, response.StatusCode);
        var posting = _factory.Repository.All.Single();
        Assert.Equal(LongText, posting.CleanText);
        Assert.Equal(html, posting.RawHtml);
        Assert.Equal("https://jobs.example.com/1", posting.SourceUrl);
    }

    [Fact]
    public async Task Post_WithUrlThatFails_Returns422WithReason()
    {
        var response = await _client.PostAsJsonAsync("/postings", new { url = "https://jobs.example.com/missing" });

        Assert.Equal(HttpStatusCode.UnprocessableEntity, response.StatusCode);
        var body = await ReadJsonAsync(response);
        Assert.Contains("404", body.GetProperty("error").GetString());
    }

    [Fact]
    public async Task GetStatus_ForKnownId_ReturnsPosting()
    {
        var created = await ReadJsonAsync(await _client.PostAsJsonAsync("/postings", new { text = LongText }));
        var id = created.GetProperty("id").GetGuid();

        var response = await _client.GetAsync($"/postings/{id}/status");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var body = await ReadJsonAsync(response);
        Assert.Equal(id, body.GetProperty("id").GetGuid());
        Assert.Equal("queued", body.GetProperty("status").GetString());
        Assert.Equal(JsonValueKind.Null, body.GetProperty("error").ValueKind);
        Assert.True(body.TryGetProperty("created_at", out _));
        Assert.True(body.TryGetProperty("updated_at", out _));
    }

    [Fact]
    public async Task Post_WithMetadata_StoresItAndStatusReturnsIt()
    {
        var created = await ReadJsonAsync(await _client.PostAsJsonAsync(
            "/postings",
            new { text = LongText, company = " Acme ", title = "Backend Engineer", external_id = "acme-be" }));
        var id = created.GetProperty("id").GetGuid();

        var body = await ReadJsonAsync(await _client.GetAsync($"/postings/{id}/status"));

        Assert.Equal("Acme", body.GetProperty("company").GetString());
        Assert.Equal("Backend Engineer", body.GetProperty("title").GetString());
        Assert.Equal("acme-be", body.GetProperty("external_id").GetString());
    }

    [Fact]
    public async Task Post_DuplicateWithMetadata_FillsOnlyMissingFields()
    {
        await _client.PostAsJsonAsync("/postings", new { text = LongText, title = "Original Title" });

        var response = await _client.PostAsJsonAsync(
            "/postings",
            new { text = LongText, company = "Acme", title = "New Title", external_id = "acme-be" });

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var body = await ReadJsonAsync(response);
        Assert.True(body.GetProperty("duplicate").GetBoolean());
        var posting = _factory.Repository.All.Single();
        Assert.Equal("Acme", posting.Company);
        Assert.Equal("Original Title", posting.Title);
        Assert.Equal("acme-be", posting.ExternalId);
    }

    [Fact]
    public async Task Post_ExternalIdUsedByAnotherPosting_Returns409()
    {
        await _client.PostAsJsonAsync("/postings", new { text = LongText, external_id = "acme-be" });

        var response = await _client.PostAsJsonAsync(
            "/postings", new { text = LongText + "\nDifferent posting.", external_id = "acme-be" });

        Assert.Equal(HttpStatusCode.Conflict, response.StatusCode);
        Assert.Single(_factory.Repository.All);
    }

    [Fact]
    public async Task Post_DuplicateClaimingAnotherPostingsExternalId_Returns409()
    {
        await _client.PostAsJsonAsync("/postings", new { text = LongText, external_id = "acme-be" });
        await _client.PostAsJsonAsync("/postings", new { text = LongText + "\nSecond posting." });

        var response = await _client.PostAsJsonAsync(
            "/postings", new { text = LongText + "\nSecond posting.", external_id = "acme-be" });

        Assert.Equal(HttpStatusCode.Conflict, response.StatusCode);
        Assert.Null(_factory.Repository.All.Single(p => p.CleanText.EndsWith("Second posting.")).ExternalId);
    }

    [Fact]
    public async Task GetStatus_ForUnknownId_Returns404()
    {
        var response = await _client.GetAsync($"/postings/{Guid.NewGuid()}/status");

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
    }

    [Fact]
    public async Task Health_WhenDependenciesUp_Returns200()
    {
        var response = await _client.GetAsync("/health");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Fact]
    public async Task Health_WhenPostgresDown_Returns503()
    {
        _factory.Repository.Healthy = false;

        var response = await _client.GetAsync("/health");

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
        var body = await ReadJsonAsync(response);
        Assert.Equal("unhealthy", body.GetProperty("checks").GetProperty("postgres").GetProperty("status").GetString());
        Assert.Equal("healthy", body.GetProperty("checks").GetProperty("redis").GetProperty("status").GetString());
    }

    [Fact]
    public async Task Health_WhenRedisDown_Returns503()
    {
        _factory.Publisher.Healthy = false;

        var response = await _client.GetAsync("/health");

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
    }

    private static async Task<JsonElement> ReadJsonAsync(HttpResponseMessage response) =>
        await response.Content.ReadFromJsonAsync<JsonElement>();
}
