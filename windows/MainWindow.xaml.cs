using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using Windows.ApplicationModel.DataTransfer;
using Windows.Storage.Pickers;
using Windows.System;
using WinRT.Interop;

namespace MonitoringPrices;

public sealed partial class MainWindow : Window
{
    private Snapshot? book, resultBook;
    private bool showingReport;
    private string source = "", folder = "", links = "", report = "";
    private bool busy, rendering, canRetry, closing, stopping;
    private string? stopFile;
    private readonly Dictionary<int, string> edits = new();
    private readonly string prefs = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "Мониторинг цен", "winui.json");
    private readonly bool test = Environment.GetCommandLineArgs().Contains("--selftest");
    private const string Spb = "tv-spb";
    private static Visibility Show(bool value) => value ? Visibility.Visible : Visibility.Collapsed;
    private static string[] Selected(StackPanel stores) => stores.Children.OfType<CheckBox>()
        .Where(c => c.IsChecked == true).Select(c => (string)c.Tag).ToArray();

    public MainWindow()
    {
        InitializeComponent();
        try { Root.AllowDrop = true; }
        catch (COMException) { /* Drag and drop can be unavailable when elevated. */ }
        SystemBackdrop = new MicaBackdrop();
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1220, 820));
        AppWindow.Closing += (_, e) =>
        {
            if (closing) return;
            if (busy || edits.Count > 0)
            {
                e.Cancel = true;
                if (busy) Status.Text = "Дождитесь завершения операции или остановите сбор.";
                else DispatcherQueue.TryEnqueue(async () =>
                {
                    if (await Confirm("Закрыть без сохранения?", "Правки цен НОСИМО будут потеряны.", "Закрыть"))
                    { closing = true; Close(); }
                });
            }
        };
        Root.SizeChanged += (_, e) =>
        {
            var mode = e.NewSize.Width < 940 ? SplitViewDisplayMode.Overlay : SplitViewDisplayMode.Inline;
            if (Workspace.DisplayMode == mode) return;
            Workspace.DisplayMode = mode;
            Workspace.IsPaneOpen = mode == SplitViewDisplayMode.Inline;
            Workspace.PaneBackground = mode == SplitViewDisplayMode.Overlay
                ? (Brush)Application.Current.Resources["ApplicationPageBackgroundThemeBrush"] : null;
        };
        Shortcut(VirtualKey.O, () => Open(this, new RoutedEventArgs()));
        Shortcut(VirtualKey.S, () => Save(this, new RoutedEventArgs()));
        Shortcut(VirtualKey.F, () => { Search.Focus(FocusState.Keyboard); Search.SelectAll(); });
        Shortcut(VirtualKey.F1, () => Help(this, new RoutedEventArgs()));
        Root.Loaded += async (_, _) =>
        {
            if (test) { await SelfTest(); return; }
            try
            {
                if (!File.Exists(prefs)) return;
                var settings = JsonNode.Parse(File.ReadAllText(prefs))!;
                folder = settings["folder"]?.ToString() ?? "";
                Awake.IsOn = settings["awake"]?.GetValue<bool>() == true;
                string last = settings["source"]?.ToString() ?? "";
                if (File.Exists(last))
                {
                    Recent.Tag = settings;
                    Recent.Content = "Продолжить · " + Path.GetFileName(last);
                    Recent.Visibility = Visibility.Visible;
                }
            }
            catch (Exception ex) { Error(ex.Message); }
        };
    }

    private void Shortcut(VirtualKey key, Action action)
    {
        var shortcut = new Microsoft.UI.Xaml.Input.KeyboardAccelerator
        {
            Key = key, Modifiers = key == VirtualKey.F1 ? VirtualKeyModifiers.None : VirtualKeyModifiers.Control
        };
        shortcut.Invoked += (_, e) => { e.Handled = true; if (!busy) action(); };
        Root.KeyboardAccelerators.Add(shortcut);
    }

    private void Error(string message)
    {
        Notice.Message = message.Length > 380 ? message[..380] : message;
        Notice.IsOpen = true;
    }

    private async Task Guard(Func<Task> action)
    {
        if (busy) return;
        busy = true;
        Notice.IsOpen = false;
        Schedules.IsEnabled = Workspace.IsEnabled = OpenButton.IsEnabled = Welcome.IsEnabled = false;
        PairStart.IsEnabled = false;
        ReportButton.IsEnabled = Results.IsEnabled = Retry.IsEnabled = Start.IsEnabled = false;
        Progress.Visibility = Visibility.Visible;
        Progress.IsIndeterminate = true;
        try { await action(); }
        catch (Exception ex) { Error(ex.Message); Status.Text = "Операция не выполнена"; }
        finally
        {
            busy = false;
            Progress.Visibility = Visibility.Collapsed;
            Schedules.IsEnabled = Workspace.IsEnabled = OpenButton.IsEnabled = Welcome.IsEnabled = true;
            Results.IsEnabled = Retry.IsEnabled = true;
            RefreshActions();
        }
    }

    private async Task<bool> Confirm(string title, string text, string button)
    {
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = title, Content = text,
            PrimaryButtonText = button, CloseButtonText = "Отмена", DefaultButton = ContentDialogButton.Close };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }

    private T Picker<T>(T picker) where T : class
    {
        InitializeWithWindow.Initialize(picker, WindowNative.GetWindowHandle(this));
        return picker;
    }

    private async Task<string?> PickExcel()
    {
        var picker = Picker(new FileOpenPicker());
        picker.FileTypeFilter.Add(".xlsx");
        return (await picker.PickSingleFileAsync())?.Path;
    }

    private async void Open(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        if (await PickExcel() is string file) await LoadBook(file);
    });

    private async void OpenRecent(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        var saved = (JsonNode)Recent.Tag;
        await LoadBook(saved["source"]!.ToString(), saved["template"]!.ToString());
        links = saved["links"]?.ToString() ?? "";
        if (saved["stores"] is JsonArray keys)
            foreach (var box in Stores.Children.OfType<CheckBox>())
                box.IsChecked = keys.Any(k => k?.ToString() == (string)box.Tag);
        Render();
    });

    private async void NewBook(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        var files = Directory.GetFiles(Worker.Books, "*.xlsx").Order().ToArray();
        var list = new ComboBox { ItemsSource = files.Select(f => Path.GetFileNameWithoutExtension(f).Replace('_',' ')).ToList(),
            SelectedIndex = 0, HorizontalAlignment = HorizontalAlignment.Stretch };
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = "Создать из шаблона",
            Content = list, PrimaryButtonText = "Создать копию", CloseButtonText = "Отмена" };
        if (await dialog.ShowAsync() != ContentDialogResult.Primary) return;
        string file = files[list.SelectedIndex];
        string? path = await Destination(Path.GetFileNameWithoutExtension(file));
        if (path == null) return;
        File.Copy(file, path, false);
        await LoadBook(path);
    });

    private async Task<string?> Destination(string name)
    {
        var picker = Picker(new FolderPicker());
        picker.FileTypeFilter.Add("*");
        if (await picker.PickSingleFolderAsync() is not { } selected) return null;
        var filename = new TextBox { Text = name, Header = "Имя новой книги (.xlsx)" };
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = "Сохранить в " + selected.Name,
            Content = filename, PrimaryButtonText = "Создать", CloseButtonText = "Отмена" };
        if (await dialog.ShowAsync() != ContentDialogResult.Primary) return null;
        var value = filename.Text.Trim();
        if (value.Length == 0 || value.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
            throw new IOException("Введите имя файла без пути.");
        var path = Path.Combine(selected.Path, value.EndsWith(".xlsx", StringComparison.OrdinalIgnoreCase) ? value : value + ".xlsx");
        if (File.Exists(path)) throw new IOException("Такая книга уже существует. Выберите другое имя.");
        return path;
    }

    private async void PickFolder(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        var picker = Picker(new FolderPicker());
        picker.FileTypeFilter.Add("*");
        if (await picker.PickSingleFolderAsync() is { } selected) folder = selected.Path;
    });

    private async void ChooseLinks(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        if (await PickExcel() is not string file) return;
        if (file.Equals(source, StringComparison.OrdinalIgnoreCase)) throw new IOException("Нужна отдельная книга ссылок.");
        await Worker.Execute(["books"], input: new { action = "links", args = new { path = file, sheet = book!.Table } });
        links = file;
    });

    private async void CreateLinks(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        string? destination = await Destination(book!.Table == "ТВ" ? "links_tv" : "links_smart");
        if (destination == null) return;
        await Worker.Execute(["books"], input: new { action = "create", args = new { source, destination } });
        links = destination;
    });

    private async Task LoadBook(string file, string template = "all")
    {
        if (edits.Count != 0 && !await Confirm("Отменить правки?", "Несохранённые цены будут потеряны.", "Продолжить")) return;
        var data = await Worker.Preview(file, template);
        bool same = source == file;
        if (!same) { links = ""; first = null; }
        bool fixedSpb = template == "all" ? data.Template == Spb : same && !Template.IsEnabled;
        source = file;
        book = data;
        edits.Clear();
        ResetResults();
        rendering = true;
        Heading.Text = Path.GetFileName(file);
        Subtitle.Text = data.Table + " · " + file;
        Template.Visibility = Show(data.Table == "ТВ");
        Template.SelectedIndex = data.Template == Spb ? 1 : 0;
        Template.IsEnabled = !fixedSpb;
        City.Visibility = Show(data.Template == Spb);
        City.IsChecked = false;
        Links.Visibility = Show(data.Template != Spb);
        Stores.Children.Clear();
        foreach (var store in data.Columns)
        {
            var box = new CheckBox { Content = store.Name, Tag = store.Key, IsChecked = true, IsEnabled = data.Columns.Length > 1 };
            box.Checked += Selection;
            box.Unchecked += Selection;
            Stores.Children.Add(box);
        }
        Welcome.Visibility = Visibility.Collapsed;
        Workspace.Visibility = Visibility.Visible;
        Start.Visibility = Visibility.Visible;
        Search.Text = "";
        Filter.SelectedIndex = 0;
        rendering = false;
        Render();
        Status.Text = "Цены НОСИМО можно изменить в таблице";
    }

    private async void ChangeTemplate(object sender, SelectionChangedEventArgs e)
    {
        if (rendering || busy || book == null) return;
        var next = Template.SelectedIndex == 1 ? Spb : "all";
        await Guard(() => LoadBook(source, next));
        rendering = true;
        Template.SelectedIndex = book.Template == Spb ? 1 : 0;
        rendering = false;
    }

    private void TogglePane(object sender, RoutedEventArgs e) => Workspace.IsPaneOpen = !Workspace.IsPaneOpen;
    private void Selection(object sender, RoutedEventArgs e)
    {
        if (busy || rendering || book == null) return;
        canRetry = false;
        Status.Text = "Настройки обновлены";
        Render();
        RefreshActions();
    }

    private void RefreshActions()
    {
        if (book == null || busy) return;
        Folder.Content = folder == "" ? "Папка результатов…" : Path.GetFileName(folder);
        ToolTipService.SetToolTip(Folder, folder);
        LinkFile.Content = links == "" ? "Выбрать файл ссылок…" : Path.GetFileName(links);
        ToolTipService.SetToolTip(LinkFile, links);
        LinkEditor.IsEnabled = File.Exists(links);
        ReportButton.Visibility = Show(resultBook != null && edits.Count == 0);
        ReportButton.IsEnabled = !busy;
        Settings.IsEnabled = !showingReport;
        Start.Visibility = Show(!showingReport);
        Edits.Visibility = Show(edits.Count > 0);
        Start.Content = "Собрать цены";
        bool ready = Selected(Stores).Length > 0 && book.Rows.Length > 0 && (book.Template != Spb || City.IsChecked == true);
        Start.IsEnabled = ready;
        FirstName.Visibility = Show(first != null);
        FirstName.Text = first == null ? "" : "Первая таблица · " + first.Source;
        PairSelect.Content = first == null ? "Добавить вторую таблицу…" : "Убрать первую таблицу";
        PairSelect.IsEnabled = first != null || ready;
        ScheduleAdd.Content = first == null ? "Расписание для книги…" : "Расписание для обеих…";
        ScheduleAdd.IsEnabled = ready && edits.Count == 0;
        PairStart.Visibility = Show(first != null && !showingReport);
        PairStart.Content = "Собрать обе";
        PairStart.IsEnabled = ready;
        if (first != null) Start.Content = "Только текущую";
        Retry.Visibility = Show(canRetry && ready && edits.Count == 0);
        if (!ready) Status.Text = book.Rows.Length == 0 ? "В книге нет товаров" :
            book.Template == Spb ? "Подтвердите выбор города" : "Выберите хотя бы один магазин";
    }

    private void FilterChanged(object sender, RoutedEventArgs e)
    {
        if (!rendering && book != null) Render();
    }

    private static TextBlock Text(string value, double width, bool right = false) => new()
    {
        Text = value, Width = width, TextAlignment = right ? TextAlignment.Right : TextAlignment.Left,
        VerticalAlignment = VerticalAlignment.Center, TextTrimming = TextTrimming.CharacterEllipsis
    };

    private void SwitchReport(object sender, RoutedEventArgs e)
    {
        if (busy || resultBook == null || edits.Count > 0) return;
        showingReport = !showingReport;
        Heading.Text = showingReport ? "Отчёт · только чтение" : Path.GetFileName(source);
        Subtitle.Text = showingReport ? report : book!.Table + " · " + source;
        ReportButton.Content = showingReport ? "К исходной книге" : "Отчёт";
        Render();
        RefreshActions();
    }

    private void Render()
    {
        var display = showingReport ? resultBook : book;
        if (display == null) return;
        var keys = Selected(Stores);
        var cols = Enumerable.Range(0, display.Columns.Length).Where(i => keys.Contains(display.Columns[i].Key)).ToArray();
        var header = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 16, Margin = new Thickness(12, 8, 12, 8) };
        header.Children.Add(Text("Артикул", 176));
        header.Children.Add(Text("НОСИМО", 120, true));
        foreach (var i in cols) header.Children.Add(Text(display.Columns[i].Name, 158, true));
        Products.Header = header;
        Products.Items.Clear();
        int cheaper = 0, errors = 0;
        foreach (var row in display.Rows)
        {
            if (!row.Article.Contains(Search.Text.Trim(), StringComparison.OrdinalIgnoreCase)) continue;
            bool lower = cols.Any(i => row.Lower[i]);
            bool error = cols.Any(i => row.Statuses[i].Code == "error");
            if (Filter.SelectedIndex == 1 && !lower || Filter.SelectedIndex == 2 && !error ||
                Filter.SelectedIndex == 3 && !cols.Any(i => row.Statuses[i].Code is not ("fresh" or "unavailable"))) continue;
            if (lower) cheaper++;
            if (error) errors++;
            var line = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 16, Padding = new Thickness(0, 6, 0, 6) };
            var article = Text(row.Article, 176);
            ToolTipService.SetToolTip(article, row.Article);
            line.Children.Add(article);
            if (showingReport) line.Children.Add(Text(row.BaseDisplay, 120, true));
            else
            {
            var price = new TextBox { Width = 120, VerticalAlignment = VerticalAlignment.Center,
                TextAlignment = TextAlignment.Right, Text = edits.GetValueOrDefault(row.Row, row.Base) };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(price, "Цена НОСИМО " + row.Article);
            price.TextChanged += (_, _) =>
            {
                if (price.Text == row.Base) edits.Remove(row.Row);
                else edits[row.Row] = price.Text;
                RefreshActions();
            };
            line.Children.Add(price);
            }
            foreach (var i in cols)
            {
                var cell = new StackPanel { Width = 158 };
                var value = Text((row.Lower[i] ? "↓ " : "") + row.Prices[i], 158, true);
                if (row.Lower[i]) value.Foreground = (Brush)Application.Current.Resources["SystemFillColorCriticalBrush"];
                cell.Children.Add(value);
                var state = Text(row.Statuses[i].Label, 158, true);
                state.FontSize = 12;
                state.Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"];
                ToolTipService.SetToolTip(cell, row.Statuses[i].Message);
                cell.Children.Add(state);
                line.Children.Add(cell);
            }
            Products.Items.Add(line);
        }
        Summary.Text = Products.Items.Count == 0 ? "Нет совпадений. Измените запрос или фильтр." :
            $"Показано {Products.Items.Count} из {display.Rows.Length}    ·    Дешевле: {cheaper}    ·    С ошибками: {errors}";
    }

    private async Task SaveEdits()
    {
        if (edits.Count == 0 || book == null) return;
        book = await Worker.Preview(source, book.Template, new {
            fingerprint = book.Fingerprint, edits = edits.Select(p => new { row = p.Key, value = p.Value })
        });
        edits.Clear();
        canRetry = false;
        Render();
        Status.Text = "Цены сохранены. Создана резервная копия.";
    }

    private async void Save(object sender, RoutedEventArgs e) => await Guard(SaveEdits);
    private async void Discard(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        if (await Confirm("Отменить правки?", "Цены вернутся к значениям из книги.", "Отменить правки"))
        { edits.Clear(); Render(); }
    });

    private void ResetResults()
    {
        resultBook = null;
        showingReport = false;
        ReportButton.Content = "Отчёт";
        Heading.Text = Path.GetFileName(source);
        Subtitle.Text = book!.Table + " · " + source;
        report = "";
        canRetry = false;
        PairRows.Children.Clear();
        PairRows.Visibility = Visibility.Collapsed;
        Files.Items.Clear();
        Results.Visibility = Visibility.Collapsed;
    }

    private void AddFile(string label, string path)
    {
        if (string.IsNullOrWhiteSpace(path)) return;
        var item = new MenuFlyoutItem { Text = label };
        item.Click += (_, _) => Launch(path);
        Files.Items.Add(item);
        Results.Visibility = Visibility.Visible;
    }

    private void Launch(string path)
    {
        try
        {
            if (!File.Exists(path)) throw new IOException("Файл не найден.");
            Process.Start(new ProcessStartInfo(path) { UseShellExecute = true });
        }
        catch (Exception ex) { Error(ex.Message); }
    }

    private void Help(object sender, RoutedEventArgs e) => Launch(Path.Combine(Worker.Home, "guide.html"));
    private async void Fill(object sender, RoutedEventArgs e) => await Guard(() => Run("fill_links"));
    private async void UpdateBase(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        if (await Confirm("Обновить НОСИМО?", "Цены в книге будут заменены данными galaxystore.ru. Перед записью создаётся резервная копия.", "Обновить"))
            await Run("nosimo");
    });
    private async void RetryPrices(object sender, RoutedEventArgs e) => await Guard(() => Run("run", report));
    private async void Collect(object sender, RoutedEventArgs e)
    {
        if (stopFile != null)
        {
            try
            {
                File.WriteAllText(stopFile, "");
                stopping = true;
                Start.IsEnabled = false;
                Status.Text = "Остановка и сохранение…";
            }
            catch (IOException ex) { Error(ex.Message); }
            return;
        }
        await Guard(() => Run("run"));
    }

    [DllImport("kernel32.dll")]
    private static extern uint SetThreadExecutionState(uint flags);

    private async Task Run(string operation, string? retry = null)
    {
        if (book == null) return;
        if (operation != "nosimo" && !Directory.Exists(folder))
        {
            var picker = Picker(new FolderPicker());
            picker.FileTypeFilter.Add("*");
            if (await picker.PickSingleFolderAsync() is not { } target) return;
            folder = target.Path;
        }
        var keys = Selected(Stores);
        if (operation == "fill_links") keys = keys.Where(k => k is "dns" or "mts" or "mvideo" or "samsungstore").ToArray();
        if (operation != "nosimo" && keys.Length == 0) throw new IOException("Выберите магазины для этой операции.");
        bool needsLinks = keys.Any(k => k is "dns" or "mts" or "mvideo" or "samsungstore");
        if (needsLinks && operation != "nosimo" && book.Template != Spb && !File.Exists(links))
            throw new IOException("Выберите или создайте файл ссылок в настройках.");
        await SaveEdits();
        if ((await Worker.Preview(source, book.Template)).Fingerprint != book.Fingerprint)
            throw new IOException("Книга изменилась. Откройте её заново.");
        if (!test)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(prefs)!);
            File.WriteAllText(prefs, JsonSerializer.Serialize(new { source, folder, links, template = book.Template,
                stores = Selected(Stores), awake = Awake.IsOn }));
        }
        using var temp = new TemporaryFolder();
        stopFile = Path.Combine(temp.Path, "stop");
        stopping = false;
        List<string> args = [operation, "--file", source, "--json", "--stop-file", stopFile];
        if (operation == "nosimo") args.AddRange((string[])["--fingerprint", book.Fingerprint]);
        else
        {
            args.AddRange((string[])["--root", folder, "--stores", string.Join(",", keys)]);
            if (book.Template != Spb && needsLinks) args.AddRange((string[])["--links", links]);
            if (operation == "fill_links") args.Add("--only-empty");
            else args.AddRange((string[])["--template", book.Template]);
            if (retry != null) args.AddRange((string[])["--retry-report", retry]);
        }
        ResetResults();
        Render();
        Start.Visibility = Visibility.Visible;
        Start.Content = "Остановить";
        Start.IsEnabled = true;
        Status.Text = "Подготовка…";
        bool stopped = false;
        string? result = null;
        var keep = Awake.IsOn;
        try
        {
            if (keep) SetThreadExecutionState(0x80000001);
            await Worker.Execute(args, ev =>
            {
                string Field(string name) => ev[name]?.ToString() ?? "";
                switch (Field("type"))
                {
                    case "plan":
                        Progress.Maximum = Math.Max(1, ev["total"]!.GetValue<int>());
                        Progress.Value = 0;
                        Progress.IsIndeterminate = false;
                        break;
                    case "item":
                        Progress.Value = ev["done"]!.GetValue<int>();
                        if (!stopping) Status.Text = $"{Field("done")} из {Field("total")} · {Field("store")} · {Field("article")}";
                        break;
                    case "antibot":
                        if (ev["active"]!.GetValue<bool>()) Status.Text = "Проверьте окно Chrome · " + Field("site");
                        break;
                    case "notice": Error(Field("message")); break;
                    case "nothing": result = "Нет заданий. Проверьте ссылки и выбор магазинов."; break;
                    case "stopped": stopped = true; break;
                    case "saved":
                        AddFile(operation == "run" ? "Отчёт Excel" : "Изменённая книга", Field("path"));
                        if (operation == "run") report = Field("path");
                        break;
                    case "screenshot": AddFile("Снимок таблицы", Field("path")); break;
                    case "summary":
                        AddFile("Журнал", Field("log"));
                        result = "Завершено · ошибок: " + Field("errors");
                        break;
                }
            });
            Status.Text = stopped || stopping ? "Сбор остановлен" : result ?? "Готово";
            if (operation == "nosimo") { book = await Worker.Preview(source, book.Template); Render(); }
            if (report != "")
            {
                var snapshot = await Worker.Preview(report, book.Template);
                resultBook = snapshot;
                canRetry = snapshot.RetryPairs.Length > 0;
            }
        }
        finally
        {
            if (keep) SetThreadExecutionState(0x80000000);
            stopFile = null;
        }
    }

    private void OnDragOver(object sender, DragEventArgs e) =>
        e.AcceptedOperation = !busy && e.DataView.Contains(StandardDataFormats.StorageItems) ? DataPackageOperation.Copy : DataPackageOperation.None;

    private async void OnDrop(object sender, DragEventArgs e) => await Guard(async () =>
    {
        var items = await e.DataView.GetStorageItemsAsync();
        if (items.Count != 1 || !items[0].Path.EndsWith(".xlsx", StringComparison.OrdinalIgnoreCase))
            throw new IOException("Перетащите одну книгу Excel.");
        await LoadBook(items[0].Path);
    });

    private sealed class TemporaryFolder : IDisposable
    {
        public string Path { get; } = Directory.CreateTempSubdirectory("monitoring-").FullName;
        public void Dispose() => Directory.Delete(Path, true);
    }

    private async Task SelfTest()
    {
        try
        {
            using var temp = new TemporaryFolder();
            var file = Path.Combine(temp.Path, "Тест.xlsx");
            File.Copy(Directory.GetFiles(Worker.Books, "*смартфоны*.xlsx").Single(), file);
            await LoadBook(file);
            var row = book!.Rows.First();
            Search.Text = row.Article;
            if (Products.Items.Count == 0) throw new Exception("search");
            edits[row.Row] = "13579";
            await SaveEdits();
            if (book.Rows.First().Base != "13579") throw new Exception("save");
            string destination = Path.Combine(temp.Path, "Ссылки.xlsx");
            await Worker.Execute(["books"], input: new { action = "create", args = new { source, destination } });
            if (!File.Exists(destination)) throw new Exception("links");
            folder = temp.Path;
            links = destination;
            // The generated links workbook is blank. MTS never visits a shop without a URL.
            foreach (var box in Stores.Children.OfType<CheckBox>())
                box.IsChecked = (string)box.Tag == "mts";
            await Run("run");
            if (!File.Exists(report) || resultBook?.Rows.Length != book.Rows.Length)
                throw new Exception("report");
            SwitchReport(this, new RoutedEventArgs());
            if (!showingReport || Products.Items.Count == 0) throw new Exception("report view");
            SwitchReport(this, new RoutedEventArgs());
            var original = await CaptureCollection();
            var second = Path.Combine(temp.Path, "Вторая.xlsx");
            File.Copy(file, second);
            await LoadBook(second);
            links = Path.Combine(temp.Path, "Другие ссылки.xlsx");
            File.Copy(destination, links);
            foreach (var box in Stores.Children.OfType<CheckBox>())
                box.IsChecked = (string)box.Tag == "mts";
            await RunPair(original, await CaptureCollection());
            if (Files.Items.Count < 4 || PairRows.Children.Count != 2 ||
                !Directory.GetFiles(temp.Path, "Вторая.xlsx", SearchOption.AllDirectories).Any(p => p != second))
                throw new Exception("parallel reports");
        }
        catch (Exception ex)
        {
            App.Fail(ex);
        }
        Environment.Exit(0);
    }
}
