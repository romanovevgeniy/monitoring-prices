using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;

namespace MonitoringPrices;

public sealed partial class MainWindow
{
    private sealed record ScheduledBook(string Source, string Folder, string Links, string Table,
        string Template, string[] Keys, bool Awake);
    private sealed record Plan(string Id, ScheduledBook[] Jobs, int[] Days, int Start, int End,
        int Interval, bool Enabled, string Last);
    private static readonly string[] DayLabels = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
    private static readonly int[] Intervals = [0, 30, 60, 120, 180, 240, 360, 480, 720];

    private static ScheduledBook Scheduled(Collection item) => new(item.Source, item.Folder, item.Links,
        item.Book.Table, item.Book.Template, item.Keys, item.Awake);

    private static string Names(Plan plan) => string.Join(" + ", plan.Jobs.Select(j => Path.GetFileName(j.Source)));
    private static string Clock(int minutes) => $"{minutes / 60:00}:{minutes % 60:00}";
    private static string Frequency(int minutes) => minutes switch
    {
        0 => "Один раз в день",
        30 => "Каждые 30 минут",
        60 => "Каждый час",
        120 or 180 or 240 => $"Каждые {minutes / 60} часа",
        _ => $"Каждые {minutes / 60} часов"
    };

    private static TextBlock Paragraph(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap };

    private async void ScheduleCurrent(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        var current = Scheduled(await CaptureCollection());
        ScheduledBook[] jobs = first == null ? [current] : [Scheduled(first), current];
        await EditSchedule(new Plan("", jobs, [0, 1, 2, 3, 4], 540, 1080, 0, true, ""));
    });

    private async void ManageSchedules(object sender, RoutedEventArgs e) => await Guard(async () =>
    {
        while (true)
        {
            var json = await Worker.Execute(["schedule", "list"]);
            var plans = JsonSerializer.Deserialize<Plan[]>(json, new JsonSerializerOptions(JsonSerializerDefaults.Web))!;
            var panel = new StackPanel { Spacing = 12 };
            var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = "Расписание",
                CloseButtonText = "Закрыть", Content = new ScrollViewer { Content = panel, MaxHeight = 480 } };
            Plan? selected = null;
            bool delete = false;
            if (plans.Length == 0)
                panel.Children.Add(Paragraph("Откройте и настройте книгу, сохраните правки и выберите «Расписание для книги…». Для пары сначала добавьте вторую таблицу."));
            foreach (var plan in plans)
            {
                var title = Paragraph(Names(plan));
                title.Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"];
                panel.Children.Add(title);
                string days = string.Join(", ", plan.Days.Select(i => DayLabels[i]));
                string repeat = plan.Interval == 0 ? "" : $" – {Clock(plan.End)} · {Frequency(plan.Interval)}";
                panel.Children.Add(Paragraph($"{(plan.Enabled ? "Включено" : "Отключено")} · {days} · {Clock(plan.Start)}{repeat}"));
                if (!string.IsNullOrEmpty(plan.Last)) panel.Children.Add(Paragraph(plan.Last));
                var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
                var edit = new Button { Content = "Изменить" };
                edit.Click += (_, _) => { selected = plan; dialog.Hide(); };
                var remove = new Button { Content = "Удалить" };
                remove.Click += (_, _) => { selected = plan; delete = true; dialog.Hide(); };
                row.Children.Add(edit);
                row.Children.Add(remove);
                panel.Children.Add(row);
            }
            await dialog.ShowAsync();
            if (selected == null) break;
            if (!delete) await EditSchedule(selected);
            else if (await Confirm("Удалить расписание?", Names(selected) + "\nКниги и отчёты сохранятся.", "Удалить"))
                await Worker.Execute(["schedule", "delete"], input: selected);
        }
    });

    private async Task EditSchedule(Plan plan)
    {
        var panel = new StackPanel { Spacing = 10 };
        foreach (var job in plan.Jobs)
            panel.Children.Add(Paragraph($"{job.Source}\nОтчёты · {job.Folder}"));
        var enabled = new ToggleSwitch { Header = "Автоматический сбор", IsOn = plan.Enabled,
            OnContent = "Включён", OffContent = "Отключён" };
        panel.Children.Add(enabled);
        panel.Children.Add(Paragraph("Дни недели"));
        var days = DayLabels.Select((day, index) => new CheckBox { Content = day, MinWidth = 72,
            IsChecked = plan.Days.Contains(index) }).ToArray();
        foreach (var group in days.Chunk(4))
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            foreach (var check in group) row.Children.Add(check);
            panel.Children.Add(row);
        }
        var start = new TimePicker { Header = "Первый запуск", ClockIdentifier = "24HourClock",
            Time = TimeSpan.FromMinutes(plan.Start) };
        var repeat = new ComboBox { Header = "Периодичность", ItemsSource = Intervals.Select(Frequency).ToArray(),
            SelectedIndex = Array.IndexOf(Intervals, plan.Interval), HorizontalAlignment = HorizontalAlignment.Stretch };
        var end = new TimePicker { Header = "Повторять до включительно", ClockIdentifier = "24HourClock",
            Time = TimeSpan.FromMinutes(plan.End), Visibility = Show(plan.Interval != 0) };
        repeat.SelectionChanged += (_, _) => end.Visibility = Show(repeat.SelectedIndex > 0);
        panel.Children.Add(start);
        panel.Children.Add(repeat);
        panel.Children.Add(end);
        panel.Children.Add(Paragraph("Время местное. Окно можно закрыть. Компьютер должен быть включён, а вы — войти в Windows. Пропущенные запуски не переносятся."));
        var warning = new InfoBar { Severity = InfoBarSeverity.Error, IsClosable = false };
        panel.Children.Add(warning);
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = "Расписание сбора",
            Content = new ScrollViewer { Content = panel, MaxHeight = 500 },
            PrimaryButtonText = "Сохранить", CloseButtonText = "Отмена" };
        dialog.PrimaryButtonClick += async (_, args) =>
        {
            var deferral = args.GetDeferral();
            try
            {
                var updated = plan with { Days = Enumerable.Range(0, 7).Where(i => days[i].IsChecked == true).ToArray(),
                    Start = (int)start.Time.TotalMinutes, End = (int)end.Time.TotalMinutes,
                    Interval = Intervals[repeat.SelectedIndex], Enabled = enabled.IsOn };
                await Worker.Execute(["schedule", "save"], input: updated);
                Status.Text = enabled.IsOn ? "Расписание сохранено" : "Расписание отключено";
            }
            catch (Exception ex)
            {
                args.Cancel = true;
                warning.Message = ex.Message;
                warning.IsOpen = true;
                warning.StartBringIntoView();
            }
            finally { deferral.Complete(); }
        };
        await dialog.ShowAsync();
    }
}
