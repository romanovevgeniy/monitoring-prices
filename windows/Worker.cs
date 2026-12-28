using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;

namespace MonitoringPrices;

internal sealed record Store(string Key, string Name);
internal sealed record Check(string Code, string Label, string Message);
internal sealed record Product(int Row, string Article, string Base, string BaseDisplay, string[] Prices, bool[] Lower, Check[] Statuses, bool Cheaper);
internal sealed record Snapshot(string Table, string Template, string Fingerprint, Store[] Columns, Product[] Rows, JsonElement[] RetryPairs);

internal static class Worker
{
    public static readonly string Home = AppContext.BaseDirectory;
    public static readonly string Books = Path.Combine(Home, "_internal", "Таблицы");
    private static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web);

    public static async Task<Snapshot> Preview(string file, string template = "all", object? edits = null)
    {
        List<string> args = ["preview", "--file", file, "--template", template];
        if (edits != null) args.AddRange((string[])["--changes", "-"]);
        var json = await Execute(args, input: edits);
        return JsonSerializer.Deserialize<Snapshot>(json, Options) ?? throw new InvalidDataException("Нет данных книги");
    }

    public static async Task<string> Execute(List<string> args, Action<JsonNode>? progress = null, object? input = null)
    {
        var start = new ProcessStartInfo(Path.Combine(Home, "tools", "monitoring-tools.exe"))
        {
            WorkingDirectory = Home, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
            RedirectStandardInput = input != null
        };
        if (input != null) start.StandardInputEncoding = new UTF8Encoding(false);
        foreach (var arg in args) start.ArgumentList.Add(arg);
        using var process = Process.Start(start) ?? throw new IOException("Не удалось запустить сборщик.");
        var errors = process.StandardError.ReadToEndAsync();
        if (input != null)
        {
            await process.StandardInput.WriteAsync(JsonSerializer.Serialize(input, Options));
            process.StandardInput.Close();
        }
        var output = new StringBuilder();
        while (await process.StandardOutput.ReadLineAsync() is string line)
        {
            if (progress == null) output.AppendLine(line);
            else if (line.StartsWith("@@") && JsonNode.Parse(line[2..]) is JsonNode item) progress(item);
        }
        await process.WaitForExitAsync();
        string error = (await errors).Trim();
        if (process.ExitCode != 0)
        {
            if (output.Length > 0 && args[0] == "preview")
                error = JsonNode.Parse(output.ToString())?["error"]?.ToString() ?? error;
            throw new IOException(error.Length == 0 ? "Операция не выполнена." : error);
        }
        return output.ToString();
    }
}
