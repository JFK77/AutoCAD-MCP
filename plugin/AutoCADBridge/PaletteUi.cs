using System.Net.Http;
using System.Diagnostics;
using System.Reflection;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Autodesk.AutoCAD.Windows;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;
using Forms = System.Windows.Forms;
using Button = System.Windows.Controls.Button;
using Brush = System.Windows.Media.Brush;
using Brushes = System.Windows.Media.Brushes;
using CheckBox = System.Windows.Controls.CheckBox;
using ComboBox = System.Windows.Controls.ComboBox;
using Control = System.Windows.Controls.Control;
using FontFamily = System.Windows.Media.FontFamily;
using ListBox = System.Windows.Controls.ListBox;
using MessageBox = System.Windows.MessageBox;
using Orientation = System.Windows.Controls.Orientation;
using TextBox = System.Windows.Controls.TextBox;
using UserControl = System.Windows.Controls.UserControl;

namespace AutoCADBridge;

internal static class PaletteUi
{
    internal static readonly string VersionLabel = "v" + typeof(PaletteUi).Assembly
        .GetCustomAttribute<AssemblyInformationalVersionAttribute>()!.InformationalVersion;
    private static PaletteSet? palette;

    internal static void Show()
    {
        if (palette is null) {
            palette = new PaletteSet($"Primtech Symbol Modeller AI - {VersionLabel}",
                new Guid("0CFA6013-D4F7-43F8-8381-7742F09A01F8"));
            palette.MinimumSize = new System.Drawing.Size(340, 420);
            palette.AddVisual("Modeller", new ModellerControl());
        }
        palette.Visible = true;
    }

    internal static void Close()
    {
        palette?.Dispose();
        palette = null;
    }
}

internal sealed class ModellerControl : UserControl
{
    private const long MaxFileBytes = 8 * 1024 * 1024;
    private static readonly HttpClient Http = new() {
        BaseAddress = new Uri("http://127.0.0.1:8000/"),
        Timeout = TimeSpan.FromMinutes(10)
    };
    private readonly ComboBox provider = new();
    private readonly ComboBox mcpServer = new();
    private readonly ComboBox model = new() { IsEditable = true };
    private readonly TextBox baseUrl = new();
    private readonly PasswordBox apiKey = new();
    private readonly TextBox visibleKey = new() { Visibility = Visibility.Collapsed };
    private readonly Button toggleKey = new() { Content = "Show" };
    private readonly TextBlock copilotStatus = new() {
        TextWrapping = TextWrapping.Wrap, Visibility = Visibility.Collapsed, Margin = new Thickness(0, 4, 0, 2)
    };
    private readonly Button refreshCopilot = new() {
        Content = "Check Copilot sign-in / refresh models", Visibility = Visibility.Collapsed,
        Margin = new Thickness(0, 4, 0, 4)
    };
    private int copilotCheck;
    private readonly StackPanel settings = new();
    private readonly StackPanel files = new();
    private readonly TextBlock emptyFiles = new() {
        Text = "No reference files attached.", Foreground = Brush("#475569"),
        FontStyle = FontStyles.Italic, Margin = new Thickness(8)
    };
    private readonly Grid fileButtons = new();
    private readonly TextBlock fileCount = new();
    private readonly StackPanel conversation = new();
    private readonly ScrollViewer conversationScroll = new() { VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
    private readonly Grid chatPanel = new();
    private readonly ScrollViewer settingsPanel = new();
    private readonly Button chatTab = new() { Content = "Chat" };
    private readonly Button settingsTab = new() { Content = "Settings" };
    private Border? waitingMessage;
    private static readonly Brush Navy = Brush("#26357B");
    private static readonly Brush Blue = Brush("#1068B3");
    private static readonly Brush Gold = Brush("#F2B600");
    private static readonly Brush CanvasBackground = Brush("#F5F7FA");
    private static readonly Brush Muted = Brush("#475569");
    private static readonly Brush Outline = Brush("#CBD5E1");
    private static readonly Brush Soft = Brush("#F1F5F9");
    private readonly TextBox prompt = new() {
        AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, Height = 64,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto
    };
    private readonly Button send = new() { Content = "Send" };
    private readonly Button reset = new() { Content = "New chat" };
    private readonly Button retryServices = new() { Content = "Retry local services" };
    private readonly TextBlock mcpStatus = new() {
        Text = "MCP status: checking...", Foreground = Muted, TextWrapping = TextWrapping.Wrap,
        Margin = new Thickness(0, 5, 0, 5)
    };
    private readonly Button startMcp = new() { Content = "Start MCP" };
    private readonly Button stopMcp = new() { Content = "Stop MCP" };
    private readonly Button refreshMcp = new() { Content = "Refresh MCP status" };
    private string sessionId = Guid.NewGuid().ToString("N");
    private int diagnosticOffset;
    private bool started;
    private bool servicesStarting;
    private bool servicesStarted;
    private bool mcpReady;
    private bool mcpCanStop;

    internal ModellerControl()
    {
        var root = new DockPanel { Background = CanvasBackground, LastChildFill = true };
        Content = root;
        Foreground = Brushes.Black;
        FontFamily = new FontFamily("Segoe UI");
        FontSize = 13;
        var version = new TextBlock {
            Text = $"Loaded palette: {PaletteUi.VersionLabel}",
            Foreground = Brush("#D8E3FF"), FontFamily = new FontFamily("Consolas"),
            FontSize = 11, TextTrimming = TextTrimming.CharacterEllipsis,
            ToolTip = typeof(PaletteUi).Assembly.Location
        };
        var headerText = new StackPanel();
        headerText.Children.Add(new TextBlock { Text = "Primtech Symbol Modeller AI", Foreground = Brushes.White,
            FontSize = 16, FontWeight = FontWeights.Bold, TextWrapping = TextWrapping.Wrap });
        headerText.Children.Add(version);
        var header = new Border { Background = Navy, BorderBrush = Gold, BorderThickness = new Thickness(0, 4, 0, 0),
            Padding = new Thickness(14, 8, 12, 9), Child = headerText };
        DockPanel.SetDock(header, Dock.Top);
        root.Children.Add(header);

        var workspace = new DockPanel();
        root.Children.Add(workspace);
        var rail = new StackPanel { Width = 44, Background = Soft };
        DockPanel.SetDock(rail, Dock.Right);
        workspace.Children.Add(rail);
        foreach (var tab in new[] { chatTab, settingsTab }) {
            StyleButton(tab);
            tab.Height = 110;
            tab.Margin = new Thickness(0, 8, 0, 0);
            tab.Content = new TextBlock { Text = (string)tab.Content, FontWeight = FontWeights.SemiBold,
                LayoutTransform = new RotateTransform(-90) };
            rail.Children.Add(tab);
        }
        chatTab.Click += (_, _) => SelectTab(false);
        settingsTab.Click += (_, _) => SelectTab(true);
        var content = new Grid();
        workspace.Children.Add(content);
        content.Children.Add(chatPanel);
        content.Children.Add(settingsPanel);

        chatPanel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        chatPanel.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        chatPanel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        var referenceBody = new StackPanel { Margin = new Thickness(10) };
        var countHeader = new DockPanel();
        fileCount.Foreground = Blue;
        fileCount.FontWeight = FontWeights.SemiBold;
        DockPanel.SetDock(fileCount, Dock.Right);
        countHeader.Children.Add(fileCount);
        countHeader.Children.Add(new TextBlock { Text = "Reference files", FontSize = 16,
            FontWeight = FontWeights.Bold, Foreground = Brushes.Black });
        referenceBody.Children.Add(countHeader);
        var fileScroll = new ScrollViewer { Content = files, MaxHeight = 100, MinHeight = 36,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Margin = new Thickness(0, 8, 0, 8),
            Background = Soft };
        referenceBody.Children.Add(fileScroll);
        fileButtons.ColumnDefinitions.Add(new ColumnDefinition());
        fileButtons.ColumnDefinitions.Add(new ColumnDefinition());
        var add = new Button { Content = "+  Add files", Margin = new Thickness(0, 0, 4, 0) };
        var remove = new Button { Content = "Remove selected", Margin = new Thickness(4, 0, 0, 0) };
        StyleButton(add);
        StyleButton(remove);
        add.Click += AddFiles;
        remove.Click += (_, _) => RemoveSelectedFiles();
        fileButtons.Children.Add(add);
        Grid.SetColumn(remove, 1);
        fileButtons.Children.Add(remove);
        referenceBody.Children.Add(fileButtons);
        referenceBody.Children.Add(new TextBlock { Text = "PDF, DWG, PNG, JPG, TXT, CSV, MD or JSON. "
            + "Selected contents may be sent to your model provider.", Foreground = Muted,
            TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 8, 0, 0) });
        var referenceCard = Card(referenceBody);
        referenceCard.Margin = new Thickness(8, 8, 8, 4);
        chatPanel.Children.Add(referenceCard);
        UpdateFileCount();

        var transcript = new DockPanel();
        var transcriptHeading = new DockPanel { Background = Brush("#F8FAFC"), Margin = new Thickness(0, 0, 0, 4) };
        var approvalLabel = new TextBlock { Text = "\u25cf One approval per chat", Foreground = Brush("#8A5300"),
            FontSize = 11, FontWeight = FontWeights.SemiBold, Margin = new Thickness(8) };
        DockPanel.SetDock(approvalLabel, Dock.Right);
        transcriptHeading.Children.Add(approvalLabel);
        transcriptHeading.Children.Add(new TextBlock { Text = "SESSION TRANSCRIPT", Foreground = Muted,
            FontSize = 11, FontWeight = FontWeights.SemiBold, Margin = new Thickness(8) });
        DockPanel.SetDock(transcriptHeading, Dock.Top);
        transcript.Children.Add(transcriptHeading);
        conversation.Margin = new Thickness(8, 0, 8, 8);
        conversationScroll.Content = conversation;
        transcript.Children.Add(conversationScroll);
        var transcriptCard = Card(transcript);
        transcriptCard.Margin = new Thickness(8, 4, 8, 8);
        Grid.SetRow(transcriptCard, 1);
        chatPanel.Children.Add(transcriptCard);

        var composer = new StackPanel { Margin = new Thickness(12, 8, 12, 8) };
        composer.Children.Add(new TextBlock { Text = "Message (optional when files are selected)",
            Foreground = Muted, FontWeight = FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap });
        prompt.Margin = new Thickness(0, 5, 0, 8);
        prompt.Padding = new Thickness(8);
        prompt.Background = Brushes.White;
        prompt.Foreground = Brushes.Black;
        prompt.BorderBrush = Outline;
        prompt.ToolTip = "Describe the 3D solid, AutoCAD symbol, or modification.";
        var promptGrid = new Grid();
        promptGrid.Children.Add(prompt);
        var placeholder = new TextBlock { Text = "Describe the 3D solid, AutoCAD symbol, or modification...",
            Foreground = Muted, TextWrapping = TextWrapping.Wrap, IsHitTestVisible = false,
            Margin = new Thickness(9, 14, 9, 8) };
        prompt.TextChanged += (_, _) => placeholder.Visibility =
            prompt.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        promptGrid.Children.Add(placeholder);
        composer.Children.Add(promptGrid);
        var controls = new Grid();
        controls.ColumnDefinitions.Add(new ColumnDefinition());
        controls.ColumnDefinitions.Add(new ColumnDefinition());
        StyleButton(send, true);
        StyleButton(reset);
        send.Margin = new Thickness(0, 0, 4, 0);
        reset.Margin = new Thickness(4, 0, 0, 0);
        controls.Children.Add(send);
        Grid.SetColumn(reset, 1);
        controls.Children.Add(reset);
        composer.Children.Add(controls);
        var composerBorder = new Border { Background = Brushes.White, BorderBrush = Outline,
            BorderThickness = new Thickness(0, 1, 0, 0), Child = composer };
        Grid.SetRow(composerBorder, 2);
        chatPanel.Children.Add(composerBorder);

        settingsPanel.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
        settingsPanel.Content = Card(settings);
        settingsPanel.Margin = new Thickness(10);
        settings.Margin = new Thickness(14);
        settings.Children.Add(new TextBlock { Text = "Settings", FontSize = 18, FontWeight = FontWeights.Bold,
            Foreground = Brushes.Black, Margin = new Thickness(0, 0, 0, 6) });
        mcpServer.Items.Add("Primtech MCP (default)");
        mcpServer.Items.Add("CAD-MCP (daobataotie)");
        mcpServer.SelectedIndex = 0;
        AddSetting("MCP server", mcpServer,
            "CAD-MCP uses 127.0.0.1:8932. Its tools and 3D capabilities differ.");
        settings.Children.Add(mcpStatus);
        var mcpButtons = new Grid();
        mcpButtons.ColumnDefinitions.Add(new ColumnDefinition());
        mcpButtons.ColumnDefinitions.Add(new ColumnDefinition());
        StyleButton(startMcp);
        StyleButton(stopMcp);
        startMcp.Margin = new Thickness(0, 0, 4, 0);
        stopMcp.Margin = new Thickness(4, 0, 0, 0);
        mcpButtons.Children.Add(startMcp);
        Grid.SetColumn(stopMcp, 1);
        mcpButtons.Children.Add(stopMcp);
        settings.Children.Add(mcpButtons);
        StyleButton(refreshMcp);
        refreshMcp.Margin = new Thickness(0, 5, 0, 0);
        settings.Children.Add(refreshMcp);
        settings.Children.Add(new TextBlock {
            Text = "Stop only when no clients are modelling. Only palette-managed servers can be stopped here.",
            Foreground = Muted, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 8)
        });
        mcpServer.SelectionChanged += async (_, _) => await ManageMcp("status");
        startMcp.Click += async (_, _) => await ManageMcp("start");
        stopMcp.Click += async (_, _) => await ManageMcp("stop");
        refreshMcp.Click += async (_, _) => await ManageMcp("status");
        StyleButton(retryServices);
        retryServices.Click += async (_, _) => await StartServices();
        settings.Children.Add(retryServices);
        provider.Items.Add("Claude (Anthropic)");
        provider.Items.Add("OpenAI");
        provider.Items.Add("OpenAI-compatible / local");
        provider.Items.Add("GitHub Copilot");
        provider.Items.Add("Kimi (Moonshot AI)");
        provider.Items.Add(new ComboBoxItem {
            Content = "Microsoft Copilot (not connected)", IsEnabled = false,
            ToolTip = "Copilot integration requires a separate sign-in implementation. "
                + "Microsoft Copilot, Microsoft 365 Copilot and GitHub Copilot are different products."
        });
        provider.SelectedIndex = 0;
        provider.SelectionChanged += (_, _) => {
            apiKey.Password = "";
            visibleKey.Text = "";
            UpdateModels();
        };
        AddSetting("AI provider", provider, "Choose the service that will receive your references and messages.");
        AddSetting("Model name", model,
            "Optional for cloud and GitHub Copilot. Local: enter the installed model name.");
        UpdateModels();
        StyleButton(refreshCopilot);
        refreshCopilot.Click += async (_, _) => await CheckCopilot();
        settings.Children.Add(copilotStatus);
        settings.Children.Add(refreshCopilot);
        AddSetting("API base URL (local / compatible only)", baseUrl,
            "Example for Ollama: http://localhost:11434/v1. Not a chat website address.");
        AddSetting("API key (password; kept only for this session)", apiKey,
            "Claude / OpenAI / Kimi: paste your provider API key. GitHub Copilot uses GitHub sign-in.");
        var keyIndex = settings.Children.IndexOf(apiKey);
        settings.Children.Remove(apiKey);
        var keyGrid = new Grid();
        keyGrid.ColumnDefinitions.Add(new ColumnDefinition());
        keyGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        visibleKey.Background = Brushes.White;
        visibleKey.Foreground = Brushes.Black;
        visibleKey.MinHeight = 24;
        apiKey.PasswordChanged += (_, _) => {
            if (visibleKey.Visibility == Visibility.Visible && visibleKey.Text != apiKey.Password)
                visibleKey.Text = apiKey.Password;
        };
        visibleKey.TextChanged += (_, _) => {
            if (visibleKey.Visibility == Visibility.Visible && apiKey.Password != visibleKey.Text)
                apiKey.Password = visibleKey.Text;
        };
        StyleButton(toggleKey);
        toggleKey.Margin = new Thickness(6, 0, 0, 0);
        toggleKey.Click += (_, _) => {
            var reveal = visibleKey.Visibility != Visibility.Visible;
            visibleKey.Visibility = reveal ? Visibility.Visible : Visibility.Collapsed;
            apiKey.Visibility = reveal ? Visibility.Collapsed : Visibility.Visible;
            visibleKey.Text = reveal ? apiKey.Password : "";
            toggleKey.Content = reveal ? "Hide" : "Show";
        };
        keyGrid.Children.Add(apiKey);
        keyGrid.Children.Add(visibleKey);
        Grid.SetColumn(toggleKey, 1);
        keyGrid.Children.Add(toggleKey);
        settings.Children.Insert(keyIndex, keyGrid);
        settings.Children.Add(new TextBlock { Text = "Start a new chat after changing settings. "
            + "GitHub Copilot requires the SDK and a signed-in GitHub Copilot CLI account; "
            + "it is separate from Microsoft 365 Copilot. Copilot may save chat history locally.",
            Foreground = Brushes.Black, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 4) });
        SelectTab(false);
        send.Click += async (_, _) => await Send();
        reset.Click += async (_, _) => await Reset();
        Append("System", "Open a blank drawing. Local services start automatically when this palette opens. "
            + "One approval allows CAD tools for the chat. "
            + "COM can target a different active AutoCAD instance.");
        Loaded += async (_, _) => {
            if (!servicesStarted) {
                servicesStarted = true;
                await StartServices();
            }
        };
    }

    private async Task StartServices()
    {
        if (servicesStarting) return;
        servicesStarting = true;
        UpdateServiceControls();
        send.IsEnabled = false;
        Append("System", "Starting or checking local services...");
        try {
            Append("System", await PaletteServices.StartAsync());
        }
        catch (Exception ex) {
            Diagnostics.Record("palette-services", ex);
            Append("Error", "Could not check or start local services: " + ex.Message);
        }
        finally {
            servicesStarting = false;
            send.IsEnabled = true;
        }
        await ManageMcp("status");
    }

    private void UpdateServiceControls()
    {
        retryServices.IsEnabled = !servicesStarting;
        refreshMcp.IsEnabled = !servicesStarting;
        mcpServer.IsEnabled = !servicesStarting;
        startMcp.IsEnabled = !servicesStarting && !mcpReady && !mcpCanStop;
        stopMcp.IsEnabled = !servicesStarting && mcpCanStop;
    }

    private async Task ManageMcp(string action)
    {
        if (servicesStarting) return;
        servicesStarting = true;
        UpdateServiceControls();
        send.IsEnabled = false;
        try {
            var server = mcpServer.SelectedIndex == 1 ? "cad-mcp" : "primtech";
            var result = await PaletteServices.ManageMcpAsync(action, server);
            mcpReady = result.GetProperty("ok").GetBoolean();
            mcpCanStop = result.GetProperty("can_stop").GetBoolean();
            var text = $"{result.GetProperty("name").GetString()}: {result.GetProperty("detail").GetString()}";
            mcpStatus.Text = text;
            mcpStatus.Foreground = mcpReady ? Blue : Muted;
            if (action != "status") Append("System", text);
        }
        catch (Exception ex) {
            Diagnostics.Record("palette-mcp-service", ex);
            mcpReady = false;
            mcpCanStop = false;
            mcpStatus.Text = "MCP status unavailable: " + ex.Message;
            Append("Error", mcpStatus.Text);
        }
        finally {
            servicesStarting = false;
            send.IsEnabled = true;
            UpdateServiceControls();
        }
    }

    private static Brush Brush(string value) => (Brush)new BrushConverter().ConvertFromString(value)!;

    private static Border Card(UIElement content) => new() {
        Child = content, Background = Brushes.White, BorderBrush = Outline,
        BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(8)
    };

    private static void StyleButton(Button button, bool primary = false)
    {
        button.Background = primary ? Navy : Brushes.White;
        button.Foreground = primary ? Brushes.White : Brushes.Black;
        button.BorderBrush = primary ? Navy : Outline;
        button.BorderThickness = new Thickness(1);
        button.Padding = new Thickness(8, 7, 8, 7);
        button.FontWeight = FontWeights.SemiBold;
        button.MinHeight = 32;
        var template = new ControlTemplate(typeof(Button));
        var border = new FrameworkElementFactory(typeof(Border));
        border.SetValue(Border.CornerRadiusProperty, new CornerRadius(6));
        border.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Button.BackgroundProperty));
        border.SetValue(Border.BorderBrushProperty, new TemplateBindingExtension(Button.BorderBrushProperty));
        border.SetValue(Border.BorderThicknessProperty, new TemplateBindingExtension(Button.BorderThicknessProperty));
        var presenter = new FrameworkElementFactory(typeof(ContentPresenter));
        presenter.SetValue(HorizontalAlignmentProperty, System.Windows.HorizontalAlignment.Center);
        presenter.SetValue(VerticalAlignmentProperty, VerticalAlignment.Center);
        presenter.SetValue(MarginProperty, new TemplateBindingExtension(Button.PaddingProperty));
        border.AppendChild(presenter);
        template.VisualTree = border;
        var disabled = new Trigger { Property = IsEnabledProperty, Value = false };
        disabled.Setters.Add(new Setter(OpacityProperty, 0.5));
        template.Triggers.Add(disabled);
        button.Template = template;
    }

    private void SelectTab(bool showSettings)
    {
        chatPanel.Visibility = showSettings ? Visibility.Collapsed : Visibility.Visible;
        settingsPanel.Visibility = showSettings ? Visibility.Visible : Visibility.Collapsed;
        chatTab.Background = showSettings ? Soft : Brushes.White;
        settingsTab.Background = showSettings ? Brushes.White : Soft;
        chatTab.Foreground = showSettings ? Muted : Navy;
        settingsTab.Foreground = showSettings ? Navy : Muted;
        chatTab.BorderBrush = showSettings ? Outline : Navy;
        settingsTab.BorderBrush = showSettings ? Navy : Outline;
    }

    private void AddSetting(string label, Control field, string help)
    {
        settings.Children.Add(new TextBlock {
            Text = label, FontWeight = FontWeights.Bold, Foreground = Brushes.Black,
            TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 8, 0, 2)
        });
        field.Foreground = Brushes.Black;
        field.Background = Brushes.White;
        field.ToolTip = help;
        field.MinHeight = 24;
        settings.Children.Add(field);
        settings.Children.Add(new TextBlock {
            Text = help, Foreground = Brushes.Black, TextWrapping = TextWrapping.Wrap,
            Margin = new Thickness(0, 2, 0, 2)
        });
    }

    private void AddFiles(object sender, RoutedEventArgs e)
    {
        using var dialog = new Forms.OpenFileDialog {
            Multiselect = true,
            Filter = "Supported files|*.pdf;*.dwg;*.png;*.jpg;*.jpeg;*.txt;*.md;*.csv;*.json"
        };
        if (dialog.ShowDialog() != Forms.DialogResult.OK) return;
        foreach (var path in dialog.FileNames) {
            if (files.Children.OfType<CheckBox>().Any(item => string.Equals((string)item.Tag, path, StringComparison.OrdinalIgnoreCase)))
                continue;
            var content = new StackPanel();
            content.Children.Add(new TextBlock { Text = Path.GetFileName(path), FontWeight = FontWeights.SemiBold,
                Foreground = Brushes.Black, TextTrimming = TextTrimming.CharacterEllipsis });
            content.Children.Add(new TextBlock { Text = path, Foreground = Muted, FontSize = 11,
                FontFamily = new FontFamily("Consolas"), TextTrimming = TextTrimming.CharacterEllipsis });
            var item = new CheckBox { Tag = path, Content = content, IsChecked = true, ToolTip = path,
                Margin = new Thickness(8, 6, 8, 6), VerticalContentAlignment = VerticalAlignment.Center };
            item.Checked += (_, _) => UpdateFileCount();
            item.Unchecked += (_, _) => UpdateFileCount();
            files.Children.Add(item);
        }
        UpdateFileCount();
    }

    private List<string> SelectedFiles() => files.Children.OfType<CheckBox>()
        .Where(item => item.IsChecked == true).Select(item => (string)item.Tag).ToList();

    private void UpdateFileCount()
    {
        fileCount.Text = $"{SelectedFiles().Count} selected";
        if (files.Children.OfType<CheckBox>().Any()) files.Children.Remove(emptyFiles);
        else if (!files.Children.Contains(emptyFiles)) files.Children.Add(emptyFiles);
    }

    private void RemoveSelectedFiles()
    {
        foreach (var item in files.Children.OfType<CheckBox>().Where(item => item.IsChecked == true).ToArray())
            files.Children.Remove(item);
        UpdateFileCount();
    }

    private string ProviderName() => provider.SelectedIndex switch {
        0 => "anthropic",
        1 => "openai",
        2 => "openai_compatible",
        3 => "github_copilot",
        4 => "kimi",
        _ => throw new InvalidOperationException("Select a connected AI provider in Settings.")
    };

    private void UpdateModels()
    {
        model.Items.Clear();
        if (provider.SelectedIndex == 0) {
            model.Items.Add("claude-opus-4-8");
            model.Items.Add("claude-sonnet-4-5");
        }
        else if (provider.SelectedIndex == 1) {
            model.Items.Add("gpt-4o");
            model.Items.Add("gpt-4.1");
        }
        else if (provider.SelectedIndex == 4) {
            model.Items.Add("kimi-k3.1-pro");
            model.Items.Add("kimi-k3.1-pro-highspeed");
        }
        baseUrl.IsEnabled = provider.SelectedIndex == 2;
        apiKey.IsEnabled = provider.SelectedIndex != 3;
        visibleKey.IsEnabled = apiKey.IsEnabled;
        toggleKey.IsEnabled = apiKey.IsEnabled;
        model.Text = provider.SelectedIndex == 4 ? "kimi-k3.1-pro" : "";
        var isCopilot = provider.SelectedIndex == 3;
        copilotStatus.Visibility = refreshCopilot.Visibility = isCopilot ? Visibility.Visible : Visibility.Collapsed;
        copilotCheck++;
        if (isCopilot) {
            model.Items.Add("auto");
            model.Text = "auto";
            copilotStatus.Foreground = Muted;
            copilotStatus.Text = "Checking GitHub Copilot sign-in...";
            _ = CheckCopilot();
        }
    }

    private async Task CheckCopilot()
    {
        var check = ++copilotCheck;
        refreshCopilot.IsEnabled = false;
        copilotStatus.Foreground = Muted;
        copilotStatus.Text = "Checking GitHub Copilot sign-in...";
        try {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(75));
            using var response = await Http.GetAsync("api/palette/copilot/account", timeout.Token);
            var body = await response.Content.ReadAsStringAsync(timeout.Token);
            response.EnsureSuccessStatusCode();
            using var json = JsonDocument.Parse(body);
            if (check != copilotCheck) return;
            var info = json.RootElement;
            var signedIn = info.GetProperty("authenticated").GetBoolean();
            copilotStatus.Foreground = signedIn ? Brush("#1B6E3C") : Brush("#BA1A1A");
            copilotStatus.Text = info.GetProperty("message").GetString() ?? "";
            if (signedIn) {
                var current = model.Text;
                model.Items.Clear();
                model.Items.Add("auto");
                foreach (var item in info.GetProperty("models").EnumerateArray())
                    model.Items.Add(item.GetProperty("id").GetString() ?? "");
                model.Text = string.IsNullOrWhiteSpace(current) ? "auto" : current;
            }
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or JsonException) {
            if (check != copilotCheck) return;
            copilotStatus.Foreground = Brush("#BA1A1A");
            copilotStatus.Text = "Could not check GitHub Copilot. Make sure the local services are running: "
                + ex.Message;
        }
        finally {
            if (check == copilotCheck) refreshCopilot.IsEnabled = true;
        }
    }

    private static string? Optional(string value) => string.IsNullOrWhiteSpace(value) ? null : value.Trim();

    private async Task Send()
    {
        var selectedFiles = SelectedFiles();
        var text = PaletteInput.Message(prompt.Text, selectedFiles.Count > 0);
        if (text is null) { Append("System", "Enter a message or add a reference file."); return; }
        if (selectedFiles.Count > 5) { Append("Error", "Select at most five files."); return; }
        if (selectedFiles.Count > 0 && MessageBox.Show(
            "The selected documents will be read and their contents may be sent to the configured AI provider. Continue?",
            "Send reference documents", MessageBoxButton.YesNo, MessageBoxImage.Warning) != MessageBoxResult.Yes) return;

        send.IsEnabled = false;
        reset.IsEnabled = false;
        fileButtons.IsEnabled = false;
        files.IsEnabled = false;
        settings.IsEnabled = false;
        diagnosticOffset = 0;
        try {
            var attachments = new List<object>();
            foreach (var path in selectedFiles) {
                var info = new FileInfo(path);
                if (!info.Exists || info.Length == 0 || info.Length > MaxFileBytes)
                    throw new InvalidOperationException($"{info.Name}: file is missing, empty, or exceeds 8 MiB.");
                var isDwg = info.Extension.Equals(".dwg", StringComparison.OrdinalIgnoreCase);
                var bytes = isDwg
                    ? Encoding.UTF8.GetBytes(ReferenceDrawing.Extract(info.FullName))
                    : await File.ReadAllBytesAsync(path);
                attachments.Add(new {
                    name = info.Name,
                    data_base64 = Convert.ToBase64String(bytes)
                });
            }
            Append("You", text, selectedFiles.Count);
            prompt.Clear();
            var payload = new {
                session_id = sessionId, provider = ProviderName(), model = Optional(model.Text),
                mcp_server = mcpServer.SelectedIndex == 1 ? "cad-mcp" : "primtech",
                base_url = ProviderName() == "openai_compatible" ? Optional(baseUrl.Text) : null,
                api_key = ProviderName() == "github_copilot" ? "" : apiKey.Password, message = text, attachments,
                stream_progress = ProviderName() == "openai_compatible"
            };
            var response = await PostWithProgress("api/palette/turn", payload, "Preparing request");
            started = true;
            RemoveSelectedFiles();
            RemoveWaitingMessage();
            while (response.GetProperty("type").GetString() == "approval") {
                if (response.TryGetProperty("text", out var notice) && notice.ValueKind == JsonValueKind.String)
                    Append("Assistant", notice.GetString() ?? "");
                var tool = response.GetProperty("name").GetString();
                var input = response.GetProperty("input").GetRawText();
                var active = AcApp.DocumentManager.MdiActiveDocument?.Name ?? "(no active drawing)";
                var approved = MessageBox.Show(
                    $"Allow CAD tools for this chat without further prompts?\n\nFirst tool: {tool}\n\nArguments:\n{input}\n\n"
                    + "Later tools may create, modify, delete or save drawings and other data. "
                    + "Tool screenshots may include the CAD window and will be sent to the selected AI provider. "
                    + "Only approve if you trust the request and its references. Start a new chat to revoke approval.\n\n"
                    + $"This palette's active drawing: {active}\n"
                    + "The COM server may target a different active AutoCAD instance or drawing.",
                    "Approve CAD tools for this chat", MessageBoxButton.YesNo, MessageBoxImage.Warning) == MessageBoxResult.Yes;
                Append("Tool", approved ? $"CAD tools approved for this chat; first tool: {tool}" : $"{tool}: declined");
                response = await PostWithProgress("api/palette/decision", new {
                    session_id = sessionId, approval_id = response.GetProperty("approval_id").GetString(),
                    approved, approve_session = approved, api_key = ProviderName() == "github_copilot" ? "" : apiKey.Password
                }, approved ? "Executing approved tool" : "Processing decision");
            }
            var type = response.GetProperty("type").GetString();
            Append(type == "reply" ? "Assistant" : "Error",
                response.GetProperty(type == "reply" ? "text" : "message").GetString() ?? "");
        }
        catch (Exception ex) {
            RemoveWaitingMessage();
            var detail = ex is HttpRequestException { HttpRequestError: HttpRequestError.ConnectionError }
                ? "Cannot connect to the local web backend on 127.0.0.1:8000. Start both local services as described in README_DEV."
                : ex.Message;
            Append("Error", detail + "\nIf a tool was approved, its outcome may be unknown. Inspect the drawing before retrying.");
            sessionId = Guid.NewGuid().ToString("N");
            started = false;
        }
        finally {
            send.IsEnabled = true;
            reset.IsEnabled = true;
            fileButtons.IsEnabled = true;
            files.IsEnabled = true;
            settings.IsEnabled = true;
        }
    }

    private async Task Reset()
    {
        if (started) {
            try { await Post("api/palette/reset", new { session_id = sessionId }); }
            catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or JsonException) {
                Append("Error", "Could not reset the server session: " + ex.Message);
                return;
            }
        }
        sessionId = Guid.NewGuid().ToString("N");
        started = false;
        conversation.Children.Clear();
        prompt.Clear();
        Append("System", "New chat started.");
    }

    private static async Task<JsonElement> Post(string url, object value)
    {
        using var content = new StringContent(JsonSerializer.Serialize(value), Encoding.UTF8, "application/json");
        using var response = await Http.PostAsync(url, content);
        var body = await response.Content.ReadAsStringAsync();
        if (!response.IsSuccessStatusCode)
            throw new HttpRequestException($"Local service returned {(int)response.StatusCode}: {body}");
        using var document = JsonDocument.Parse(body);
        return document.RootElement.Clone();
    }

    private async Task<JsonElement> PostWithProgress(string url, object value, string initialPhase)
    {
        waitingMessage = Append("System", initialPhase + "...");
        var timer = Stopwatch.StartNew();
        var request = Post(url, value);
        string? lastRate = null;
        try {
            while (!request.IsCompleted) {
                await Task.WhenAny(request, Task.Delay(1000));
                try {
                    using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                    using var response = await Http.GetAsync($"api/palette/status/{sessionId}", timeout.Token);
                    response.EnsureSuccessStatusCode();
                    using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(timeout.Token));
                    var status = json.RootElement;
                    var phase = status.GetProperty("phase").GetString() ?? initialPhase;
                    var kind = status.TryGetProperty("activity_kind", out var activityKind)
                        ? activityKind.GetString() : null;
                    var phaseSeconds = status.TryGetProperty("phase_seconds", out var elapsed)
                        && elapsed.ValueKind == JsonValueKind.Number ? elapsed.GetDouble() : timer.Elapsed.TotalSeconds;
                    var liveText = status.TryGetProperty("live_text", out var live)
                        && live.ValueKind == JsonValueKind.String ? live.GetString() : null;
                    var detail = kind == "tool"
                        ? "Waiting for the tool to finish; no result has been confirmed yet."
                        : string.IsNullOrWhiteSpace(liveText)
                            ? "Waiting for a visible response. Some models do not stream text."
                            : "Model response so far:\n" + liveText;
                    var rate = status.GetProperty("tokens_per_second");
                    if (rate.ValueKind == JsonValueKind.Number)
                        lastRate = $"Average output: {rate.GetDouble():0.0} tokens/sec (includes waiting).";
                    var body = (StackPanel)waitingMessage.Child;
                    ((TextBox)body.Children[1]).Text = $"{phase.Replace('_', ' ')} ({phaseSeconds:0}s)\n{detail}"
                        + (kind == "model" && lastRate is not null ? "\n" + lastRate : "");
                }
                catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or JsonException) {
                    var body = (StackPanel)waitingMessage.Child;
                    ((TextBox)body.Children[1]).Text = $"{initialPhase} ({timer.Elapsed.TotalSeconds:0}s)\n"
                        + "Live status unavailable; the request may still be running.";
                }
            }
            var result = await request;
            await AppendDiagnostics();
            if (lastRate is not null) Append("System", lastRate);
            return result;
        }

        finally {
            RemoveWaitingMessage();
        }
    }

    private async Task AppendDiagnostics()
    {
        try {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(2));
            using var response = await Http.GetAsync($"api/palette/status/{sessionId}", timeout.Token);
            response.EnsureSuccessStatusCode();
            using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(timeout.Token));
            if (!json.RootElement.TryGetProperty("diagnostics", out var events) || events.ValueKind != JsonValueKind.Array) {
                Append("System", "Diagnostics are unavailable in the running backend.");
                return;
            }
            var lines = new List<string>();
            var index = 0;
            foreach (var item in events.EnumerateArray()) {
                if (index++ < diagnosticOffset) continue;
                var name = item.GetProperty("tool").GetString();
                var count = item.GetProperty("image_count").GetInt32();
                var text = item.GetProperty("event").GetString() switch {
                    "tool_started" => $"Tool started: {name}",
                    "tool_completed" => $"Tool returned: {name}" + (count > 0 ? $" ({count} image(s))" : ""),
                    "tool_failed" => $"Tool failed: {name}",
                    "image_model_request" => $"{count} image(s) prepared for the model request.",
                    "image_model_response" => "The model responded to the image request; interpretation is not confirmed.",
                    "image_copilot_result" => $"{count} image(s) attached to the Copilot tool result; model receipt is not confirmed.",
                    _ => null
                };
                if (text is not null) lines.Add(text);
            }
            diagnosticOffset = index;
            if (lines.Count > 0) Append("System", string.Join("\n", lines));
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or JsonException or InvalidOperationException) {
            Append("System", "Could not retrieve tool diagnostics: " + ex.Message);
        }
    }

    private void RemoveWaitingMessage()
    {
        if (waitingMessage is not null) conversation.Children.Remove(waitingMessage);
        waitingMessage = null;
    }

    private Border Append(string role, string text, int attachmentCount = 0)
    {
        var isUser = role == "You";
        var body = new StackPanel();
        var header = new DockPanel();
        if (attachmentCount > 0) {
            var badge = new TextBlock { Text = $"{attachmentCount} file{(attachmentCount == 1 ? "" : "s")} attached",
                Foreground = isUser ? Brushes.White : Muted, FontSize = 11 };
            DockPanel.SetDock(badge, Dock.Right);
            header.Children.Add(badge);
        }
        header.Children.Add(new TextBlock { Text = role.ToUpperInvariant(), FontWeight = FontWeights.Bold,
            FontSize = 11, Foreground = isUser ? Gold : role == "Error" ? Brush("#BA1A1A") : Blue });
        body.Children.Add(header);
        body.Children.Add(new TextBox {
            Text = text, IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap,
            BorderThickness = new Thickness(0), Background = Brushes.Transparent,
            Foreground = isUser ? Brushes.White : Brushes.Black, Padding = new Thickness(0, 4, 0, 0),
            VerticalScrollBarVisibility = ScrollBarVisibility.Disabled
        });
        var bubble = new Border {
            Child = body, Background = isUser ? Navy : Soft, BorderBrush = isUser ? Navy : Outline,
            BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(8), Padding = new Thickness(10),
            Margin = new Thickness(isUser ? 24 : 0, 4, 0, 4), HorizontalAlignment = System.Windows.HorizontalAlignment.Stretch
        };
        conversation.Children.Add(bubble);
        conversationScroll.Dispatcher.BeginInvoke(
            System.Windows.Threading.DispatcherPriority.Loaded, new Action(conversationScroll.ScrollToEnd));
        return bubble;
    }
}
