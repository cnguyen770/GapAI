using System.Security.Cryptography;
using System.Text;

namespace Ingest.Api.Text;

public static class ContentHasher
{
    public static string Compute(string cleanText)
    {
        var bytes = SHA256.HashData(Encoding.UTF8.GetBytes(cleanText.ToLowerInvariant()));
        return Convert.ToHexString(bytes).ToLowerInvariant();
    }
}
