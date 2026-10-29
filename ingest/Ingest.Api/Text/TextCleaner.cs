using System.Text;
using System.Text.RegularExpressions;
using AngleSharp.Dom;
using AngleSharp.Html.Parser;

namespace Ingest.Api.Text;

public static partial class TextCleaner
{
    private static readonly string DroppedSelector = "script, style, nav, header, footer, noscript, template";

    private static readonly HashSet<string> BlockElements = new(StringComparer.OrdinalIgnoreCase)
    {
        "address", "article", "aside", "blockquote", "caption", "dd", "details", "dialog", "div", "dl", "dt",
        "fieldset", "figcaption", "figure", "form", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "main",
        "ol", "p", "pre", "section", "summary", "table", "tbody", "thead", "tfoot", "tr", "ul",
    };

    private static readonly HashSet<string> CellElements = new(StringComparer.OrdinalIgnoreCase) { "td", "th" };

    [GeneratedRegex(@"[^\S\n]+")]
    private static partial Regex HorizontalWhitespace();

    public static string CleanHtml(string html)
    {
        var document = new HtmlParser().ParseDocument(html);
        foreach (var element in document.QuerySelectorAll(DroppedSelector).ToList())
        {
            element.Remove();
        }

        var root = (INode?)document.Body ?? document.DocumentElement;
        var builder = new StringBuilder();
        AppendText(root, builder);
        return Normalize(builder.ToString());
    }

    public static string Normalize(string text)
    {
        var lines = text
            .Replace("\r\n", "\n")
            .Replace('\r', '\n')
            .Split('\n')
            .Select(line => HorizontalWhitespace().Replace(line, " ").Trim())
            .Where(line => line.Length > 0);
        return string.Join('\n', lines);
    }

    private static void AppendText(INode node, StringBuilder builder)
    {
        foreach (var child in node.ChildNodes)
        {
            switch (child)
            {
                case IText text:
                    builder.Append(text.Data);
                    break;
                case IElement element when element.LocalName == "br":
                    builder.Append('\n');
                    break;
                case IElement element:
                    var separator = BlockElements.Contains(element.LocalName) ? "\n"
                        : CellElements.Contains(element.LocalName) ? " "
                        : "";
                    builder.Append(separator);
                    AppendText(element, builder);
                    builder.Append(separator);
                    break;
            }
        }
    }
}
