using System.Diagnostics;
using System.IO;
using System.Text.Json;

namespace AutoCADBridge;

internal static class PaletteServices
{
    internal static async Task<string> StartAsync()
    {
        var report = await RunAsync();
        return string.Join("\n", report.EnumerateArray().Select(item =>
            $"{item.GetProperty("name").GetString()}: "
            + $"{(item.GetProperty("ok").GetBoolean() ? "ready" : "ERROR")} "
            + $"({item.GetProperty("detail").GetString()})"));
    }

    internal static Task<JsonElement> ManageMcpAsync(string action, string server) => RunAsync(action, server);

    private static async Task<JsonElement> RunAsync(params string[] arguments)
    {
        var configPath = Path.Combine(Path.GetDirectoryName(typeof(PaletteServices).Assembly.Location)!,
            "palette-services.json");
        if (!File.Exists(configPath))
            throw new FileNotFoundException("Palette service settings are missing. Reinstall the palette.", configPath);
        using var config = JsonDocument.Parse(await File.ReadAllTextAsync(configPath));
        var root = config.RootElement.GetProperty("project_root").GetString()
            ?? throw new InvalidOperationException("Palette project path is missing.");
        var python = config.RootElement.GetProperty("python_path").GetString()
            ?? throw new InvalidOperationException("Palette Python path is missing.");
        var script = Path.Combine(root, "scripts", "ensure_palette_services.py");
        var info = new ProcessStartInfo(python) {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true
        };
        info.ArgumentList.Add(script);
        info.ArgumentList.Add(configPath);
        foreach (var argument in arguments) info.ArgumentList.Add(argument);
        using var process = Process.Start(info)
            ?? throw new InvalidOperationException("Could not start the palette service manager.");
        var output = process.StandardOutput.ReadToEndAsync();
        var errors = process.StandardError.ReadToEndAsync();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(60));
        try {
            await process.WaitForExitAsync(timeout.Token);
        } catch (OperationCanceledException) {
            throw new TimeoutException("Service management did not finish in 60 seconds; it may still be running.");
        }
        var stdout = await output;
        var stderr = await errors;
        if (process.ExitCode != 0)
            throw new InvalidOperationException($"Service management exited with code {process.ExitCode}: {stderr.Trim()}");
        using var report = JsonDocument.Parse(stdout);
        return report.RootElement.Clone();
    }
}
