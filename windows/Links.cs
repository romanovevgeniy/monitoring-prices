using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json.Nodes;

namespace MonitoringPrices;

public sealed partial class MainWindow
{
    private async void EditLinks(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        var sheet = book!.Table;
        var response = await Worker.Execute(["books"], input: new { action = "links", args = new { path = links, sheet } });
        var data = JsonNode.Parse(response)!;
        var rows = data["rows"]!.AsArray().Select(r => r!.AsArray()).ToList();
        var choices = new ComboBox { Header = "Товар и магазин", HorizontalAlignment = HorizontalAlignment.Stretch };
        var search = new TextBox { Header = "Поиск по артикулу или магазину" };
        var address = new TextBox { Header = "Ссылка, прочерк или пустая ячейка" };
        var message = new TextBlock { TextWrapping = TextWrapping.Wrap };
        var content = new StackPanel { Spacing = 10 };
        foreach (var element in new UIElement[] { search, choices, address, message }) content.Children.Add(element);
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = "Ссылки на товары", Content = content,
            PrimaryButtonText = "Сохранить", CloseButtonText = "Отмена", IsPrimaryButtonEnabled = false };
        var values = new Dictionary<int, string>();
        var indices = new List<int>();
        int current = -1;
        void FilterLinks()
        {
            current = -1;
            choices.Items.Clear();
            indices.Clear();
            for (int i = 0; i < rows.Count; i++)
            {
                var name = $"{rows[i][2]} · {rows[i][3]}";
                if (!name.Contains(search.Text.Trim(), StringComparison.OrdinalIgnoreCase)) continue;
                indices.Add(i);
                choices.Items.Add(name);
            }
            address.IsEnabled = indices.Count != 0;
            if (indices.Count != 0) choices.SelectedIndex = 0;
            else address.Text = "";
        }
        choices.SelectionChanged += (_, _) =>
        {
            if (choices.SelectedIndex < 0) return;
            current = indices[choices.SelectedIndex];
            address.Text = values.GetValueOrDefault(current, rows[current][4]!.ToString());
        };
        address.TextChanged += (_, _) =>
        {
            if (current < 0) return;
            if (address.Text == rows[current][4]!.ToString()) values.Remove(current);
            else values[current] = address.Text;
            dialog.IsPrimaryButtonEnabled = values.Count > 0;
            message.Text = $"Изменено ссылок: {values.Count}";
        };
        search.TextChanged += (_, _) => FilterLinks();
        FilterLinks();
        dialog.PrimaryButtonClick += async (_, args) =>
        {
            var pending = args.GetDeferral();
            try
            {
                content.IsHitTestVisible = false;
                var changes = new {
                    fingerprint = data["fingerprint"]!.ToString(),
                    edits = values.Select(p => new object[] { rows[p.Key][0]!.GetValue<int>(), rows[p.Key][1]!.GetValue<int>(), p.Value }).ToArray()
                };
                await Worker.Execute(["books"], input: new { action = "links", args = new { path = links, sheet, changes } });
                Status.Text = "Ссылки сохранены";
            }
            catch (IOException ex) { message.Text = ex.Message; args.Cancel = true; }
            finally { content.IsHitTestVisible = true; pending.Complete(); }
        };
        await dialog.ShowAsync();
    });
}
