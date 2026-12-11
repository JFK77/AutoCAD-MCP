namespace AutoCADBridge;

internal static class PaletteInput
{
    internal static string? Message(string prompt, bool hasAttachments)
    {
        var text = prompt.Trim();
        if (text.Length > 0) return text;
        return hasAttachments
            ? "Review the attached references and ask me for any details needed to model them."
            : null;
    }
}
