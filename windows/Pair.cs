using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.IO;
using System.Linq;
using System.Threading.Tasks;

namespace MonitoringPrices;

public sealed partial class MainWindow
{
    private sealed record Collection(string Source, string Folder, string Links, Snapshot Book, string[] Keys, bool Awake);
    private Collection? first;
    private readonly List<Button> pairStops = new();

    private async Task<Collection> CaptureCollection()
    {
        var keys = Selected(Stores);
        if (book == null || book.Rows.Length == 0 || keys.Length == 0 ||
            (book.Template == Spb && City.IsChecked != true))
            throw new IOException("Проверьте товары, магазины и подтверждение города.");
        if (!Directory.Exists(folder)) throw new IOException("Выберите папку результатов.");
        bool needsLinks = book.Template != Spb && keys.Any(k => k is "dns" or "mts" or "mvideo" or "samsungstore");
        if (needsLinks && !File.Exists(links)) throw new IOException("Выберите файл ссылок.");
        await SaveEdits();
        return new(source, folder, needsLinks ? links : "", book, keys, Awake.IsOn);
    }

    private async void AddSecond(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        if (first != null)
        {
            first = null;
            Status.Text = "Выбрана одна таблица";
            return;
        }
        if (await PickExcel() is not string file) return;
        if (Same(file, source)) throw new IOException("Выберите другую книгу.");
        var saved = await CaptureCollection();
        await LoadBook(file);
        first = saved;
        Status.Text = "Настройте вторую таблицу и нажмите «Собрать обе»";
    });

    private static bool Same(string a, string b) =>
        string.Equals(Path.GetFullPath(a), Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase);

    private async void CollectPair(object sender, RoutedEventArgs e)
    {
        if (pairStops.Count > 0)
        {
            foreach (var stop in pairStops) StopJob(stop);
            return;
        }
        if (first is Collection saved) await Guard(async () => await RunPair(saved, await CaptureCollection()));
    }

    private void StopJob(Button button)
    {
        if (!button.IsEnabled) return;
        try
        {
            File.WriteAllText((string)button.Tag, "");
            button.IsEnabled = false;
            button.Content = "Остановка…";
        }
        catch (Exception ex) { Error(ex.Message); }
    }

    private async Task RunPair(Collection a, Collection b)
    {
        if (Same(a.Source, b.Source)) throw new IOException("Выберите две разные книги.");
        if (a.Links != "" && b.Links != "" && Same(a.Links, b.Links))
            throw new IOException("Для одновременного сбора выберите разные файлы ссылок.");
        if (Same(a.Folder, b.Folder) && a.Book.Table == b.Book.Table &&
            a.Book.Template == b.Book.Template && Same(Path.GetFileName(a.Source), Path.GetFileName(b.Source)))
            throw new IOException("Совпадают имена отчётов. Выберите другую папку результатов.");
        using var temp = new TemporaryFolder();
        ResetResults();
        Render();
        PairRows.Visibility = Visibility.Visible;
        PairStart.Content = "Остановить обе";
        PairStart.IsEnabled = true;
        Start.Visibility = Visibility.Collapsed;
        Status.Text = "Сбор двух таблиц…";
        Progress.IsIndeterminate = false;
        Progress.Value = 0;
        int[] done = [0, 0], total = [0, 0];
        bool keep = a.Awake || b.Awake;

        async Task CollectOne(Collection job, int index)
        {
            string name = Path.GetFileName(job.Source);
            string flag = Path.Combine(temp.Path, $"stop-{index}");
            var stop = new Button { Content = "Остановить", Tag = flag };
            stop.Click += (_, _) => StopJob(stop);
            pairStops.Add(stop);
            var label = new TextBlock { Text = name + " · Подготовка…", TextWrapping = TextWrapping.Wrap,
                VerticalAlignment = VerticalAlignment.Center };
            var row = new Grid { ColumnSpacing = 8 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var checks = new ObservableCollection<string>();
            var details = new Button { Content = "Цены", IsEnabled = false, Flyout = new Flyout {
                Content = new ListView { ItemsSource = checks, Width = 340, Height = 260, SelectionMode = ListViewSelectionMode.None }
            }};
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Grid.SetColumn(details, 1);
            row.Children.Add(details);
            Grid.SetColumn(stop, 2);
            row.Children.Add(label);
            row.Children.Add(stop);
            PairRows.Children.Add(row);
            string result = "Нет итогового события";
            bool stopped = false;
            try
            {
                if ((await Worker.Preview(job.Source, job.Book.Template)).Fingerprint != job.Book.Fingerprint)
                    throw new IOException("Книга изменилась. Откройте её заново.");
                List<string> args = ["run", "--json", "--parallel", "--file", job.Source, "--root", job.Folder,
                    "--stores", string.Join(",", job.Keys), "--template", job.Book.Template, "--stop-file", flag];
                string data = test ? job.Folder : Path.GetDirectoryName(prefs)!;
                args.AddRange((string[])["--history-db", Path.Combine(data, "history.sqlite3")]);
                if (job.Links != "") args.AddRange((string[])["--links", job.Links]);
                await Worker.Execute(args, ev =>
                {
                    string Field(string key) => ev[key]?.ToString() ?? "";
                    switch (Field("type"))
                    {
                        case "plan":
                        case "item":
                            if (Field("type") == "item")
                            {
                                string value = ev["price"] == null ? Field("status") : Field("price") + " ₽";
                                checks.Add($"{Field("article")} · {Field("store")} · {value}");
                                details.IsEnabled = true;
                            }
                            total[index] = ev["total"]!.GetValue<int>();
                            done[index] = ev["done"]?.GetValue<int>() ?? 0;
                            Progress.Maximum = Math.Max(1, total.Sum());
                            Progress.Value = done.Sum();
                            label.Text = $"{name} · {done[index]} из {total[index]} · {Field("store")} {Field("article")}";
                            break;
                        case "antibot":
                            if (ev["active"]!.GetValue<bool>()) label.Text = name + " · Проверьте Chrome · " + Field("site");
                            break;
                        case "notice": Error(name + " · " + Field("message")); break;
                        case "nothing": result = "Нет заданий"; break;
                        case "stopped": stopped = true; break;
                        case "saved": AddFile(name + " · Excel", Field("path")); break;
                        case "screenshot": AddFile(name + " · PNG", Field("path")); break;
                        case "summary":
                            result = "Готово · ошибок: " + Field("errors");
                            AddFile(name + " · Журнал", Field("log"));
                            break;
                    }
                });
                if (stopped) result = "Остановлено";
            }
            catch (Exception ex) { result = "Ошибка · " + ex.Message; }
            finally
            {
                stop.IsEnabled = false;
                stop.Visibility = Visibility.Collapsed;
                label.Text = name + " · " + result;
            }
        }

        try
        {
            if (keep) SetThreadExecutionState(0x80000001);
            await Task.WhenAll(CollectOne(a, 0), CollectOne(b, 1));
            Status.Text = "Сбор двух таблиц завершён";
        }
        finally
        {
            pairStops.Clear();
            if (keep) SetThreadExecutionState(0x80000000);
        }
    }
}
