using Ingest.Api.Fetching;
using Ingest.Api.Postings;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Hosting;

namespace Ingest.Tests;

public sealed class IngestApiFactory : WebApplicationFactory<Program>
{
    public InMemoryPostingRepository Repository { get; } = new();
    public FakePublisher Publisher { get; } = new();
    public FakeUrlFetcher Fetcher { get; } = new();

    protected override void ConfigureWebHost(IWebHostBuilder builder)
    {
        builder.ConfigureTestServices(services =>
        {
            services.RemoveAll<IPostingRepository>();
            services.RemoveAll<IPostingPublisher>();
            services.RemoveAll<IUrlFetcher>();
            services.RemoveAll<IHostedService>();
            services.AddSingleton<IPostingRepository>(Repository);
            services.AddSingleton<IPostingPublisher>(Publisher);
            services.AddSingleton<IUrlFetcher>(Fetcher);
        });
    }
}
