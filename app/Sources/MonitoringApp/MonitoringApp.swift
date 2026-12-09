import AppKit
import SwiftUI

// Сборка идёт Command Line Tools без Xcode: плагина SwiftUIMacros там нет, поэтому @State/@AppStorage
// не используются — состояние интерфейса живёт в @Observable-моделях (Observation-макросы в тулчейне есть).

@main
struct MonitoringApp: App {
    @NSApplicationDelegateAdaptor private var appDelegate: AppDelegate
    private let model = AppModel()

    var body: some Scene {
        Window("Мониторинг цен", id: "main") {
            RootView(model: model)
                .frame(minWidth: 860, minHeight: 720)
                .onAppear { appDelegate.model = model }
        }
        .windowResizability(.contentMinSize)
        .defaultSize(width: 1120, height: 900)
        .commands {
            CommandGroup(replacing: .help) {
                Button("Справка «Мониторинг цен»") { model.openHelp() }
                    .keyboardShortcut("?", modifiers: .command)
            }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var model: AppModel?
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let model, model.needsCloseCheck else { return .terminateNow }
        Task { sender.reply(toApplicationShouldTerminate: await model.prepareToClose()) }
        return .terminateLater
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

struct StoreOption: Identifiable, Equatable {
    let key: String
    let name: String
    var id: String { key }
}

/// Корневая модель: папка проекта, выбранная таблица и магазины, целевая папка, файл ссылок и раннер.
@Observable
final class AppModel {
    let project = ProjectLocation()
    private(set) var runner: MonitorRunner?
    var showFolderPicker = false
    var wrongFolder = false
    let preview = WorkbookPreview()
    private(set) var guidedStep = 0
    var showAdvanced = false
    var showJournal = false
    private var preparingToClose = false

    /// Таблица мониторинга, которую обновляем (любой .xlsx).
    private(set) var sourceFile: URL?
    /// Тип таблицы, определённый по заголовкам: «ТВ», «Смартфоны» или nil, если формат незнаком.
    private(set) var detectedTable: String?
    private(set) var isDetecting = false
    /// Магазины выбранной таблицы и отмеченные галочками (запоминаются отдельно для ТВ и смартфонов).
    private(set) var availableStores: [StoreOption] = []
    private(set) var selectedStores: Set<String> = []
    private var legacyStores: [StoreOption] = []
    private(set) var monitoringTemplate = "all"
    var supportsAllStoresTemplate: Bool { Set(legacyStores.map(\.key)) != ["samsungstore"] }
    var isSpbTemplate: Bool { detectedTable == "ТВ" && monitoringTemplate == "tv-spb" }
    private var storesSettingsKey: String {
        "stores.\(detectedTable ?? "")." + (isSpbTemplate ? "tv-spb" : "all")
    }
    /// Основная папка: «Ссылки» (links_tv.xlsx, links_smart.xlsx) и папки дней «2026-10-22» с подпапками
    /// ТВ, Смартфоны, Ссылки (копия), Скриншоты, Логи. Спрашивается при первом запуске.
    private(set) var rootDirectory: URL?

    /// Файл ссылок выбранной таблицы — в «Ссылки» основной папки (создаётся или переносится при первом запуске).
    var linksFile: URL? {
        guard let rootDirectory, let table = detectedTable else { return nil }
        return rootDirectory.appending(path: "Ссылки/\(table == "ТВ" ? "links_tv" : "links_smart").xlsx")
    }

    /// Файл ссылок, выбранный вручную до появления основной папки, — переносится в «Ссылки» при первом запуске.
    private var legacyLinksFile: URL? { UserDefaults.standard.url(forKey: "linksFile") }

    var canStart: Bool {
        sourceFile != nil && detectedTable != nil && rootDirectory != nil && !(runner?.isBusy ?? true) && !preview.isLoading && !preview.isSaving
    }
    /// «Запустить» — нужен хотя бы один отмеченный магазин.
    var canStartPrices: Bool { canStart && !selectedStores.isEmpty && (preview.snapshot?.count ?? 0) > 0 }
    var allStoresSelected: Bool { !availableStores.isEmpty && selectedStores.count == availableStores.count }

    init() {
        let defaults = UserDefaults.standard
        rootDirectory = defaults.url(forKey: "rootDirectory")
        if project.directory != nil { runner = MonitorRunner(project: project) }
        if let saved = defaults.url(forKey: "sourceFile"), FileManager.default.fileExists(atPath: saved.path) {
            setSource(saved)
        }
        // Служебный запуск для проверки: open "Мониторинг цен.app" --args --autostart <xlsx> <основная папка> [аргументы run.py]
        let args = ProcessInfo.processInfo.arguments
        if let i = args.firstIndex(of: "--autostart"), i + 2 < args.count {
            let file = URL(filePath: args[i + 1]), root = URL(filePath: args[i + 2])
            let extra = Array(args[(i + 3)...])
            Task {
                try? await Task.sleep(for: .seconds(3))
                runner?.start(file: file, root: root, extraArguments: extra)
            }
        }
        // Служебная проверка автозаполнения: --autofill <xlsx> <основная папка>
        if let i = args.firstIndex(of: "--autofill"), i + 2 < args.count {
            let file = URL(filePath: args[i + 1]), root = URL(filePath: args[i + 2])
            Task {
                try? await Task.sleep(for: .seconds(3))
                runner?.fillLinks(file: file, root: root)
            }
        }
    }

    /// Руководство пользователя (docs/guide.html) — открывается в браузере.
    func openHelp() {
        guard let guide = project.helpFile else { return }
        NSWorkspace.shared.open(guide)
    }

    func choose(_ url: URL) {
        wrongFolder = !project.choose(url)
        if !wrongFolder { runner = MonitorRunner(project: project) }
    }

    func setSource(_ chosen: URL) {
        guard !(runner?.isBusy ?? false), !preview.isSaving else { return }
        if preview.isDirty {
            Task { if await preview.save(project: project) { setSource(chosen) } }
            return
        }
        let bundled = isBundledWorkbook(chosen)
        if bundled && rootDirectory == nil && !selectRoot() { return }
        let url = adoptIntoRoot(chosen)
        if bundled && isBundledWorkbook(url) {
            let alert = NSAlert()
            alert.messageText = "Не удалось скопировать таблицу"
            alert.informativeText = "Выберите рабочую папку, в которую приложение может записывать файлы."
            alert.runModal()
            return
        }
        guidedStep = 0
        runner = MonitorRunner(project: project)
        sourceFile = url
        detectedTable = nil
        availableStores = []
        UserDefaults.standard.set(url, forKey: "sourceFile")
        guard project.directory != nil else { return }
        isDetecting = true
        Task {
            let result = await TableDetector.detect(url, project: project)
            guard sourceFile == url else { return }
            detectedTable = result?.table
            legacyStores = result?.stores ?? []
            monitoringTemplate = detectedTable == "ТВ" ? (UserDefaults.standard.string(forKey: "template.ТВ") ?? "tv-spb") : "all"
            if !supportsAllStoresTemplate { monitoringTemplate = "tv-spb" }
            updateTemplateStores()
            isDetecting = false
            refreshPreview()
        }
    }

    func setTemplate(_ template: String) {
        guard detectedTable == "ТВ", canStart, ["all", "tv-spb"].contains(template) else { return }
        guard template != "all" || supportsAllStoresTemplate else { return }
        monitoringTemplate = template
        UserDefaults.standard.set(template, forKey: "template.ТВ")
        updateTemplateStores()
        runner = MonitorRunner(project: project)
        refreshPreview()
    }

    private func updateTemplateStores() {
        availableStores = isSpbTemplate ? [StoreOption(key: "samsungstore", name: "samsungstore · Санкт-Петербург")] : legacyStores
        let defaults = UserDefaults.standard
        let saved = defaults.stringArray(forKey: storesSettingsKey)
            ?? (isSpbTemplate ? nil : detectedTable.flatMap { defaults.stringArray(forKey: "stores.\($0)") })
        selectedStores = availableStores.count == 1 ? Set(availableStores.map(\.key))
            : Set(saved ?? availableStores.map(\.key)).intersection(availableStores.map(\.key))
    }

    func toggleStore(_ key: String) {
        if selectedStores.contains(key) { selectedStores.remove(key) } else { selectedStores.insert(key) }
        saveStores()
        runner = MonitorRunner(project: project)
        refreshPreview()
    }

    func toggleAllStores() {
        selectedStores = allStoresSelected ? [] : Set(availableStores.map(\.key))
        saveStores()
        runner = MonitorRunner(project: project)
        refreshPreview()
    }

    private func saveStores() {
        guard detectedTable != nil else { return }
        // порядок как в таблице — так удобнее читать в настройках
        UserDefaults.standard.set(availableStores.map(\.key).filter(selectedStores.contains), forKey: storesSettingsKey)
    }

    /// Выбор основной папки (при первом запуске — сразу). Можно создать новую прямо в окне выбора.
    func chooseRoot() {
        if selectRoot(), let sourceFile { setSource(sourceFile) }
    }

    private func selectRoot() -> Bool {
        let panel = NSOpenPanel()
        panel.title = "Основная папка мониторинга"
        panel.message = "Где хранить мониторинг: здесь появятся папка «Ссылки» и папки по датам "
            + "(ТВ, Смартфоны, Ссылки, Скриншоты, Логи). Можно создать новую папку."
        panel.prompt = "Выбрать"
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.directoryURL = rootDirectory ?? URL.documentsDirectory
        guard panel.runModal() == .OK, let url = panel.url else { return false }
        rootDirectory = url
        UserDefaults.standard.set(url, forKey: "rootDirectory")
        return true
    }

    /// Папка рабочих таблиц в основной папке.
    var tablesDirectory: URL? { rootDirectory?.appending(path: "Таблицы") }

    private var bundledTablesDirectory: URL? {
        guard project.bundledTools != nil else { return nil }
        return Bundle.main.resourceURL?.appending(path: "Таблицы")
    }

    var sourcePickerDirectory: URL? {
        let candidates = [tablesDirectory, bundledTablesDirectory, project.directory?.appending(path: "Таблицы")]
        return candidates.compactMap { $0 }.first { directory in
            let files = try? FileManager.default.contentsOfDirectory(atPath: directory.path)
            return files?.contains { $0.lowercased().hasSuffix(".xlsx") } == true
        } ?? sourceFile?.deletingLastPathComponent()
    }

    private func isBundledWorkbook(_ url: URL) -> Bool {
        guard let bundledTablesDirectory else { return false }
        return url.resolvingSymlinksInPath().deletingLastPathComponent().path
            == bundledTablesDirectory.resolvingSymlinksInPath().path
    }

    /// Таблица из другого места копируется в «Таблицы» основной папки, дальше работаем с копией.
    /// Если там уже есть другой файл с тем же именем — спрашиваем: заменить (старый — в резервные копии) или оставить.
    private func adoptIntoRoot(_ url: URL) -> URL {
        guard let dir = tablesDirectory,
              url.deletingLastPathComponent().standardizedFileURL.path != dir.standardizedFileURL.path else { return url }
        let fm = FileManager.default
        let dst = dir.appending(path: url.lastPathComponent)
        do {
            try fm.createDirectory(at: dir, withIntermediateDirectories: true)
            if fm.fileExists(atPath: dst.path) {
                if fm.contentsEqual(atPath: url.path, andPath: dst.path) { return dst }
                let alert = NSAlert()
                alert.messageText = "В «Таблицы» уже есть «\(url.lastPathComponent)»"
                alert.informativeText = "Заменить его выбранным файлом? Прежний сохранится в «Таблицы/Резервные копии таблиц»."
                alert.addButton(withTitle: "Заменить")
                alert.addButton(withTitle: "Оставить прежний")
                guard alert.runModal() == .alertFirstButtonReturn else { return dst }
                let backups = dir.appending(path: "Резервные копии таблиц")
                try fm.createDirectory(at: backups, withIntermediateDirectories: true)
                let stamp = Date.now.formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false))
                    .replacingOccurrences(of: ":", with: "-")
                let stem = url.deletingPathExtension().lastPathComponent
                try fm.moveItem(at: dst, to: backups.appending(path: "\(stem) \(stamp).xlsx"))
            }
            try fm.copyItem(at: url, to: dst)
            return dst
        } catch {
            return url  // не получилось скопировать — работаем с файлом на месте
        }
    }

    var needsCloseCheck: Bool { preview.isDirty || preview.isSaving || runner?.isBusy == true }

    func prepareToClose() async -> Bool {
        guard !preparingToClose, !preview.isSaving else { return false }
        preparingToClose = true
        defer { preparingToClose = false }
        if preview.isDirty {
            let alert = NSAlert()
            alert.messageText = "Сохранить изменения НОСИМО?"
            alert.informativeText = "В таблице есть несохранённые цены."
            alert.addButton(withTitle: "Сохранить")
            alert.addButton(withTitle: "Не сохранять")
            alert.addButton(withTitle: "Отмена")
            switch alert.runModal() {
            case .alertFirstButtonReturn:
                guard await preview.save(project: project) else { return false }
            case .alertSecondButtonReturn: preview.discard(project: project, reload: false)
            default: return false
            }
        }
        if runner?.isBusy == true {
            let alert = NSAlert()
            alert.messageText = "Идёт мониторинг"
            alert.informativeText = "Остановить сбор и закрыть программу? Уже собранные цены сохранятся."
            alert.addButton(withTitle: "Остановить и закрыть")
            alert.addButton(withTitle: "Отмена")
            guard alert.runModal() == .alertFirstButtonReturn else { return false }
            runner?.stop()
            for _ in 0..<150 {
                if runner?.isBusy != true { return true }
                try? await Task.sleep(for: .milliseconds(200))
            }
            return false
        }
        return true
    }

    func requestStep(_ index: Int) {
        guard (0...2).contains(index), !(runner?.isBusy ?? false), !preview.isSaving,
              index == 0 || canStartPrices else { return }
        Task {
            guard await preview.save(project: project), !(runner?.isBusy ?? false) else { return }
            guidedStep = index
            refreshPreview()
        }
    }

    func refreshPreview() {
        let result: URL?
        if guidedStep == 2, let runner, !runner.isBusy, runner.mode == .prices {
            result = runner.savedFiles.first
        }
        else { result = nil }
        preview.load(result ?? sourceFile, project: project, template: monitoringTemplate,
                     stores: availableStores.map(\.key).filter(selectedStores.contains))
    }

    func phaseChanged() {
        if runner?.isBusy == true { guidedStep = 2 }
        else { refreshPreview() }
    }

    func fillLinks() {
        Task {
            guard await preview.save(project: project) else { return }
            performFillLinks()
            if runner?.isBusy == true { guidedStep = 2 }
        }
    }

    func updateNosimo() {
        Task {
            guard await preview.save(project: project) else { return }
            performUpdateNosimo()
            if runner?.isBusy == true { guidedStep = 2 }
        }
    }

    private func performFillLinks() {
        guard canStart, !isSpbTemplate, let sourceFile, let rootDirectory else { return }
        let alert = NSAlert()
        alert.messageText = "Заполнить ссылки автоматически?"
        alert.informativeText = """
            Ссылки будут подобраны заново для таблицы «\(sourceFile.lastPathComponent)»:
            ТВ — М.Видео и DNS, смартфоны — М.Видео, DNS, МТС и samsungstore (по модели и памяти; \
            на М.Видео — сначала карточки самого М.Видео, иначе продавец маркетплейса). Берётся самая дешёвая карточка в наличии.
            Если товар не найден, прежняя ссылка останется. Копия текущего файла сохранится в «Резервные копии ссылок».
            """
        alert.addButton(withTitle: "Заполнить")
        alert.addButton(withTitle: "Отмена")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        runner?.fillLinks(file: sourceFile, root: rootDirectory, links: linksFile, legacyLinks: legacyLinksFile)
    }

    var hasLinksFile: Bool {
        linksFile.map { FileManager.default.fileExists(atPath: $0.path) } ?? false
    }

    func openOrCreateLinks() {
        guard !isSpbTemplate else { return }
        if let linksFile, hasLinksFile {
            NSWorkspace.shared.open(linksFile)
            return
        }
        Task {
            guard await preview.save(project: project), canStart, !isSpbTemplate,
                  let sourceFile, let rootDirectory, let linksFile else { return }
            guidedStep = 2
            runner?.createLinks(file: sourceFile, root: rootDirectory, links: linksFile, legacyLinks: legacyLinksFile)
        }
    }

    private func performUpdateNosimo() {
        guard canStart, let sourceFile else { return }
        let alert = NSAlert()
        alert.messageText = "Обновить цены НОСИМО с galaxystore.ru?"
        alert.informativeText = """
            Колонка НОСИМО в таблице «\(sourceFile.lastPathComponent)» будет заполнена ценами с galaxystore.ru \
            (вместо цен из 1С). Если товара нет в наличии — всё равно ставится цена, если его нет на сайте — «-».
            Копия файла сохранится в «Резервные копии таблиц» рядом с ним.
            """
        alert.addButton(withTitle: "Обновить")
        alert.addButton(withTitle: "Отмена")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        runner?.updateNosimo(file: sourceFile)
    }

    func retryFailed() {
        guard canStartPrices else { return }
        Task {
            guard await preview.save(project: project), canStartPrices,
                  !(preview.snapshot?.retryPairs.isEmpty ?? true),
                  let report = preview.file, let sourceFile, let rootDirectory else { return }
            guidedStep = 2
            let stores = availableStores.map(\.key).filter(selectedStores.contains).joined(separator: ",")
            runner?.start(file: sourceFile, root: rootDirectory, links: linksFile, legacyLinks: legacyLinksFile,
                extraArguments: ["--template", monitoringTemplate, "--stores", stores, "--retry-report", report.path])
        }
    }

    func start() {
        guard canStartPrices else { return }
        Task {
            guard await preview.save(project: project), canStartPrices,
                  let sourceFile, let rootDirectory else { return }
            guidedStep = 2
            let stores = allStoresSelected ? [] : ["--stores", availableStores.map(\.key).filter(selectedStores.contains).joined(separator: ",")]
            runner?.start(file: sourceFile, root: rootDirectory, links: linksFile, legacyLinks: legacyLinksFile,
                          extraArguments: ["--template", monitoringTemplate] + stores)
        }
    }

    /// Папка дня в основной папке.
    var todayFolderName: String { Date.now.formatted(.iso8601.year().month().day()) }
}

/// Определяет тип таблицы и её магазины через `run.py --detect` — единая логика с Python-частью.
enum TableDetector {
    static func detect(_ file: URL, project: ProjectLocation) async -> (table: String, stores: [StoreOption])? {
        guard let dir = project.directory, let command = project.command(["run.py", "--detect", file.path]) else {
            return nil
        }
        return await withCheckedContinuation { (continuation: CheckedContinuation<(table: String, stores: [StoreOption])?, Never>) in
            let process = Process()
            process.executableURL = command.executable
            process.arguments = command.arguments
            process.currentDirectoryURL = dir
            let pipe = Pipe()
            process.standardOutput = pipe
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { _ in
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
                guard let table = json?["table"] as? String else { return continuation.resume(returning: nil) }
                let stores = (json?["stores"] as? [[String: String]] ?? []).compactMap { item -> StoreOption? in
                    guard let key = item["key"], let name = item["name"] else { return nil }
                    return StoreOption(key: key, name: name)
                }
                continuation.resume(returning: (table, stores))
            }
            do {
                try process.run()
            } catch {
                continuation.resume(returning: nil)
            }
        }
    }
}

struct RootView: View {
    let model: AppModel

    var body: some View {
        if let runner = model.runner {
            ContentView(model: model, runner: runner)
        } else {
            ProjectPickerView(model: model)
        }
    }
}

struct ProjectPickerView: View {
    let model: AppModel

    var body: some View {
        ContentUnavailableView {
            Label("Не найдена папка мониторинга", systemImage: "folder.badge.questionmark")
        } description: {
            Text("Укажите папку, где лежат run.py и .venv.")
            if model.wrongFolder {
                Text("В выбранной папке нет run.py или .venv").foregroundStyle(.red)
            }
        } actions: {
            Button("Выбрать папку…") { model.showFolderPicker = true }
                .buttonStyle(.borderedProminent)
        }
        .fileImporter(
            isPresented: Binding(get: { model.showFolderPicker }, set: { model.showFolderPicker = $0 }),
            allowedContentTypes: [.folder]
        ) { result in
            if case .success(let url) = result { model.choose(url) }
        }
    }
}
