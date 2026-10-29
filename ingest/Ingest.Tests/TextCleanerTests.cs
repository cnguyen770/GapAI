using Ingest.Api.Text;

namespace Ingest.Tests;

public class TextCleanerTests
{
    [Fact]
    public void CleanHtml_RemovesScriptAndStyle()
    {
        var html = "<html><head><style>p { color: red; }</style></head><body>" +
                   "<script>alert('x')</script><p>Senior Engineer</p><noscript>enable js</noscript></body></html>";

        Assert.Equal("Senior Engineer", TextCleaner.CleanHtml(html));
    }

    [Fact]
    public void CleanHtml_RemovesNavHeaderAndFooter()
    {
        var html = "<body><header>Logo</header><nav>Jobs | About</nav><main><p>Role</p></main><footer>(c)</footer></body>";

        Assert.Equal("Role", TextCleaner.CleanHtml(html));
    }

    [Fact]
    public void CleanHtml_CollapsesWhitespace()
    {
        var html = "<p>  Build    APIs \t in   C#  </p>";

        Assert.Equal("Build APIs in C#", TextCleaner.CleanHtml(html));
    }

    [Fact]
    public void CleanHtml_BlockElementsBecomeLineBreaks()
    {
        var html = "<h1>Backend Engineer</h1><div>About us</div><ul><li>C#</li><li>Postgres</li></ul>" +
                   "<p>Line one<br>Line two</p><span>inline</span> <b>text</b>";

        Assert.Equal(
            "Backend Engineer\nAbout us\nC#\nPostgres\nLine one\nLine two\ninline text",
            TextCleaner.CleanHtml(html));
    }

    [Fact]
    public void Normalize_PlainTextOnlyChangesWhitespace()
    {
        var text = "  Requirements:\r\n\r\n\r\n -   5+ years  of C#\t\n- Docker   \n";

        Assert.Equal("Requirements:\n- 5+ years of C#\n- Docker", TextCleaner.Normalize(text));
    }

    [Fact]
    public void Normalize_LeavesCleanTextUnchanged()
    {
        var text = "Requirements:\n- 5+ years of C#\n- Docker";

        Assert.Equal(text, TextCleaner.Normalize(text));
    }
}
