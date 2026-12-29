using System.Linq;
using Microsoft.UI.Xaml;
using System;
using System.IO;

namespace MonitoringPrices;

public partial class App : Application
{
    private MainWindow? window;
    public App()
    {
        if (Environment.GetCommandLineArgs().Contains("--selftest"))
        {
            UnhandledException += (_, e) => Fail(e.Exception);
            AppDomain.CurrentDomain.UnhandledException += (_, e) => Fail(e.ExceptionObject);
        }
        InitializeComponent();
    }

    internal static void Fail(object error)
    {
        File.WriteAllText(Path.Combine(Path.GetTempPath(), "monitoring-winui-error.txt"), error.ToString());
        Environment.Exit(1);
    }
    protected override async void OnLaunched(LaunchActivatedEventArgs args)
    {
        if (Environment.GetCommandLineArgs() is [_, "--scheduled", var id])
        {
            try
            {
                await Worker.Execute(["schedule", "run", id]);
                Environment.Exit(0);
            }
            catch (Exception) { Environment.Exit(1); }
            return;
        }
        try
        {
            window = new MainWindow();
            window.Activate();
        }
        catch (Exception ex) when (Environment.GetCommandLineArgs().Contains("--selftest"))
        {
            Fail(ex);
        }
    }
}
