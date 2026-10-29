using System.Net;
using System.Net.Sockets;

namespace Ingest.Api.Fetching;

public sealed class UrlGuard
{
    private readonly IHostResolver _resolver;

    public UrlGuard(IHostResolver resolver)
    {
        _resolver = resolver;
    }

    public async Task<IPAddress[]> CheckAsync(Uri uri, CancellationToken ct)
    {
        if (!uri.IsAbsoluteUri || (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps))
        {
            throw new UrlFetchException("Only http and https URLs are allowed.");
        }
        return await ResolveAllowedAsync(uri.IdnHost, ct);
    }

    public async Task<IPAddress[]> ResolveAllowedAsync(string host, CancellationToken ct)
    {
        IPAddress[] addresses;
        if (IPAddress.TryParse(host.Trim('[', ']'), out var literal))
        {
            addresses = [literal];
        }
        else
        {
            try
            {
                addresses = await _resolver.ResolveAsync(host, ct);
            }
            catch (SocketException)
            {
                throw new UrlFetchException($"Could not resolve host '{host}'.");
            }
        }

        if (addresses.Length == 0)
        {
            throw new UrlFetchException($"Could not resolve host '{host}'.");
        }
        if (addresses.Any(IsBlocked))
        {
            throw new UrlFetchException($"Host '{host}' resolves to a disallowed address.");
        }
        return addresses;
    }

    public static bool IsBlocked(IPAddress address)
    {
        if (address.IsIPv4MappedToIPv6)
        {
            address = address.MapToIPv4();
        }

        if (address.AddressFamily == AddressFamily.InterNetwork)
        {
            var b = address.GetAddressBytes();
            return b[0] == 0
                || b[0] == 10
                || b[0] == 127
                || (b[0] == 169 && b[1] == 254)
                || (b[0] == 172 && b[1] >= 16 && b[1] <= 31)
                || (b[0] == 192 && b[1] == 168)
                || b[0] >= 224;
        }

        if (address.AddressFamily == AddressFamily.InterNetworkV6)
        {
            var b = address.GetAddressBytes();
            return IPAddress.IsLoopback(address)
                || address.Equals(IPAddress.IPv6Any)
                || address.IsIPv6LinkLocal
                || address.IsIPv6SiteLocal
                || address.IsIPv6Multicast
                || (b[0] & 0xFE) == 0xFC;
        }

        return true;
    }
}
