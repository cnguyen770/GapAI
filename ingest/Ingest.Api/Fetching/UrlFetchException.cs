namespace Ingest.Api.Fetching;

public sealed class UrlFetchException : Exception
{
    public UrlFetchException(string message) : base(message)
    {
    }
}
