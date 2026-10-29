using System.Net;
using System.Net.Sockets;
using System.Text;

namespace Ingest.Api.Fetching;

public sealed class HttpUrlFetcher : IUrlFetcher
{
    public static readonly TimeSpan Timeout = TimeSpan.FromSeconds(10);
    public const int MaxBytes = 2 * 1024 * 1024;
    public const int MaxRedirects = 3;

    private readonly HttpClient _client;
    private readonly UrlGuard _guard;

    public HttpUrlFetcher(HttpClient client, UrlGuard guard)
    {
        _client = client;
        _guard = guard;
    }

    public static SocketsHttpHandler CreateHandler(UrlGuard guard) => new()
    {
        AllowAutoRedirect = false,
        UseProxy = false,
        AutomaticDecompression = DecompressionMethods.All,
        ConnectTimeout = Timeout,
        ConnectCallback = async (context, ct) =>
        {
            var addresses = await guard.ResolveAllowedAsync(context.DnsEndPoint.Host, ct);
            var socket = new Socket(SocketType.Stream, ProtocolType.Tcp) { NoDelay = true };
            try
            {
                await socket.ConnectAsync(addresses, context.DnsEndPoint.Port, ct);
                return new NetworkStream(socket, ownsSocket: true);
            }
            catch
            {
                socket.Dispose();
                throw;
            }
        },
    };

    public async Task<FetchedPage> FetchAsync(Uri uri, CancellationToken ct)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(Timeout);
        try
        {
            return await FetchFollowingRedirectsAsync(uri, timeout.Token);
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            throw new UrlFetchException($"Timed out after {Timeout.TotalSeconds:0} seconds.");
        }
        catch (HttpRequestException ex) when (ex.InnerException is UrlFetchException inner)
        {
            throw inner;
        }
        catch (HttpRequestException ex)
        {
            throw new UrlFetchException($"Request failed: {ex.Message}");
        }
    }

    private async Task<FetchedPage> FetchFollowingRedirectsAsync(Uri uri, CancellationToken ct)
    {
        var current = uri;
        for (var redirects = 0; ; redirects++)
        {
            await _guard.CheckAsync(current, ct);

            using var request = new HttpRequestMessage(HttpMethod.Get, current);
            using var response = await _client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, ct);

            if (IsRedirect(response.StatusCode))
            {
                if (redirects >= MaxRedirects)
                {
                    throw new UrlFetchException($"Too many redirects (max {MaxRedirects}).");
                }
                var location = response.Headers.Location
                    ?? throw new UrlFetchException("Redirect without a Location header.");
                current = location.IsAbsoluteUri ? location : new Uri(current, location);
                continue;
            }

            if (!response.IsSuccessStatusCode)
            {
                throw new UrlFetchException($"Upstream returned HTTP {(int)response.StatusCode}.");
            }
            if (response.Content.Headers.ContentLength > MaxBytes)
            {
                throw new UrlFetchException("Response exceeds the 2 MB limit.");
            }

            var body = await ReadCappedAsync(response.Content, ct);
            var encoding = GetEncoding(response.Content.Headers.ContentType?.CharSet);
            return new FetchedPage(encoding.GetString(body), response.Content.Headers.ContentType?.MediaType);
        }
    }

    private static async Task<byte[]> ReadCappedAsync(HttpContent content, CancellationToken ct)
    {
        await using var stream = await content.ReadAsStreamAsync(ct);
        using var buffer = new MemoryStream();
        var chunk = new byte[81920];
        int read;
        while ((read = await stream.ReadAsync(chunk, ct)) > 0)
        {
            if (buffer.Length + read > MaxBytes)
            {
                throw new UrlFetchException("Response exceeds the 2 MB limit.");
            }
            buffer.Write(chunk, 0, read);
        }
        return buffer.ToArray();
    }

    private static Encoding GetEncoding(string? charset)
    {
        if (string.IsNullOrWhiteSpace(charset))
        {
            return Encoding.UTF8;
        }
        try
        {
            return Encoding.GetEncoding(charset.Trim('"'));
        }
        catch (ArgumentException)
        {
            return Encoding.UTF8;
        }
    }

    private static bool IsRedirect(HttpStatusCode status) => status is
        HttpStatusCode.MovedPermanently or
        HttpStatusCode.Found or
        HttpStatusCode.SeeOther or
        HttpStatusCode.TemporaryRedirect or
        HttpStatusCode.PermanentRedirect;
}
