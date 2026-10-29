using Ingest.Api.Text;

namespace Ingest.Tests;

public class ContentHasherTests
{
    [Fact]
    public void SameTextWithDifferentWhitespaceAndCase_GivesSameHash()
    {
        var a = ContentHasher.Compute(TextCleaner.Normalize("Senior Engineer\nBuild APIs in C#"));
        var b = ContentHasher.Compute(TextCleaner.Normalize("  SENIOR   engineer \r\n\r\n build apis\tin c#  "));

        Assert.Equal(a, b);
    }

    [Fact]
    public void Hash_IsLowercaseSha256Hex()
    {
        var hash = ContentHasher.Compute("abc");

        Assert.Equal("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", hash);
    }

    [Fact]
    public void DifferentText_GivesDifferentHash()
    {
        Assert.NotEqual(ContentHasher.Compute("Senior Engineer"), ContentHasher.Compute("Junior Engineer"));
    }
}
