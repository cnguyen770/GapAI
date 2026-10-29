using System.Net;
using Ingest.Api.Fetching;

namespace Ingest.Tests;

public class UrlGuardTests
{
    private readonly UrlGuard _guard = new(new FakeHostResolver(new()
    {
        ["jobs.example.com"] = [IPAddress.Parse("93.184.216.34")],
        ["internal.example.com"] = [IPAddress.Parse("93.184.216.34"), IPAddress.Parse("10.0.0.5")],
    }));

    [Theory]
    [InlineData("http://127.0.0.1/")]
    [InlineData("http://[::1]/")]
    [InlineData("http://10.1.2.3/")]
    [InlineData("http://172.16.0.1/")]
    [InlineData("http://172.31.255.255/")]
    [InlineData("http://192.168.1.1/")]
    [InlineData("http://169.254.169.254/latest/meta-data/")]
    [InlineData("http://[fc00::1]/")]
    [InlineData("http://[fd12:3456::1]/")]
    [InlineData("http://[fe80::1]/")]
    [InlineData("http://[::ffff:127.0.0.1]/")]
    [InlineData("http://0.0.0.0/")]
    [InlineData("file:///etc/passwd")]
    [InlineData("ftp://jobs.example.com/posting.txt")]
    [InlineData("https://internal.example.com/")]
    [InlineData("https://unresolvable.example.com/")]
    public async Task Rejects(string url)
    {
        await Assert.ThrowsAsync<UrlFetchException>(() => _guard.CheckAsync(new Uri(url), CancellationToken.None));
    }

    [Theory]
    [InlineData("https://jobs.example.com/postings/123")]
    [InlineData("http://jobs.example.com/")]
    [InlineData("https://172.32.0.1/")]
    public async Task AllowsPublicHttpUrls(string url)
    {
        var addresses = await _guard.CheckAsync(new Uri(url), CancellationToken.None);

        Assert.NotEmpty(addresses);
    }
}
