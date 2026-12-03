import QtQuick
import QtQuick.Layouts
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid
import org.kde.plasma.plasma5support as Plasma5Support
import org.kde.kirigami as Kirigami
import org.kde.taskmanager as TaskManager

PlasmoidItem {
    id: root
    property var info: null
    property string actionError: ""
    property bool polling: false
    property int pendingActions: 0
    readonly property bool vertical: Plasmoid.formFactor === PlasmaCore.Types.Vertical
    readonly property bool serviceUp: !!info && info.service === true
    readonly property bool connected: serviceUp && !!info.connected && typeof info.profile === "number"
    readonly property bool paused: serviceUp && !!info.paused
    readonly property var active: connected ? info.profiles[info.profile] : null
    readonly property var activeApp: serviceUp && info.activeApp && info.apps
        ? info.apps.find(function(a) { return a.id === info.activeApp; }) || null : null
    // What lighting edits apply to: the active app rule, else the active profile.
    readonly property var context: activeApp || active
    readonly property string profileText: connected ? String(info.profile + 1) : "–"

    // ---- focused window (window-aware switching)
    property var lastWindow: null        // last focused window that is not Plasma itself
    property bool detecting: false
    property string sentKey: ""
    property double sentAt: 0
    function windowAt(index) {
        if (!index || !index.valid) return null;
        var appId = tasks.data(index, TaskManager.AbstractTasksModel.AppId) || "";
        if (!appId || appId === "org.kde.plasmashell" || appId === "io.github.notlatif.ksdcx.editor" || appId === "sdcx-keypad-editor") return null;
        return {
            appId: appId,
            name: tasks.data(index, TaskManager.AbstractTasksModel.AppName) || appId,
            title: tasks.data(index, Qt.DisplayRole) || "",
            pid: tasks.data(index, TaskManager.AbstractTasksModel.AppPid) || 0,
            launcher: String(tasks.data(index, TaskManager.AbstractTasksModel.LauncherUrlWithoutIcon) || "")
        };
    }
    function titleMatters(win) {
        if (!serviceUp || !info.apps) return false;
        return info.apps.some(function(a) { return a.enabled && a.title && a.appId.toLowerCase() === win.appId.toLowerCase(); });
    }
    function trackWindow() {
        var win = windowAt(tasks.activeTask);
        if (!win) return;                   // desktop, panel or this popup: keep the last window
        if (detecting) {
            detecting = false;
            run("app add --window " + shellQuote(JSON.stringify(win)));
        }
        var key = win.appId + "|" + win.pid;
        var titleOnly = key === sentKey && (!lastWindow || lastWindow.title !== win.title);
        lastWindow = win;
        if (key === sentKey && !(titleOnly && titleMatters(win) && Date.now() - sentAt > 1000)) return;
        sendContext(win);
    }
    function sendContext(win) {
        sentKey = win.appId + "|" + win.pid;
        sentAt = Date.now();
        run("context " + shellQuote(JSON.stringify(win)));
    }
    function addWindow(win) { if (win) run("app add --window " + shellQuote(JSON.stringify(win))); }
    function appArgs(app) { return " --id " + shellQuote(app.id); }

    function shellQuote(value) { return "'" + String(value).replace(/'/g, "'\\''") + "'"; }
    function codePath() {
        return decodeURIComponent(Qt.resolvedUrl("../code/sdcx_keypad.py").toString().replace(/^file:\/\//, ""));
    }
    function command(args) { return "python3 -I " + shellQuote(codePath()) + " --json " + args; }
    readonly property string statusCommand: command("status")

    function refresh() {
        if (polling || pendingActions > 0) return;
        polling = true;
        executable.connectSource(statusCommand);
    }
    // Every client command prints the daemon's new status, so actions update the view directly.
    function run(args) {
        actionError = "";
        pendingActions++;
        executable.connectSource(command(args) + " # " + Date.now());
    }
    function runShell(line) { executable.connectSource(line); }

    function profileArg(index) { return " --profile " + (index + 1); }
    function setProfile(index) { run("profile " + (index + 1)); }
    readonly property bool hasApps: serviceUp && !!info.apps && info.apps.some(function(a) { return a.enabled; })
    // Picking a profile from the widget leaves window-aware switching; the app slot enters it.
    function pickProfile(profile) {
        if (profile.slotReserved && hasApps) run("apps-enter");
        else run("profile " + (profile.index + 1) + (info.appsEnabled && hasApps ? " --leave-apps" : ""));
    }
    function setWindowAware(on) { if (on) run("apps-enter"); else setOption("appsEnabled", "0"); }
    function toggleAppLock() {
        if (info.lockedApp) run("app-lock");
        else if (activeApp) run("app-lock --id " + shellQuote(activeApp.id));
    }
    function step(delta) { run(delta > 0 ? "next" : "prev"); }
    function setAllowed(list) { run("allow " + shellQuote(list.length ? list.map(function(p) { return p + 1; }).join(",") : "all")); }
    function toggleAllowed(index, on) {
        // The app slot follows window-aware switching and is not ticked by hand.
        var list = [], normal = 0;
        for (var i = 0; i < info.profiles.length; i++) {
            if (info.profiles[i].slot) continue;
            normal++;
            var inCycle = i === index ? on : info.profiles[i].allowed;
            if (inCycle) list.push(i);
        }
        if (!list.length) {
            if (!info.defaultActive) { actionError = i18n("At least one profile must stay in the cycle (or add an enabled Default to use only the app slot)."); return; }
            list = [info.appSlot];
        }
        setAllowed(list.length === normal && normal === info.profiles.length ? [] : list);
    }
    // Lighting edits go to the active app rule when one is loaded, else the profile.
    function targetArg() {
        if (activeApp) return " --app " + shellQuote(activeApp.id);
        return connected ? profileArg(info.profile) : "";
    }
    function setLight(field, value) {
        var arg = field === "mono" ? (value ? 1 : 0) : value;
        run("light" + targetArg() + " --" + field + " " + shellQuote(arg));
    }
    function setKey(key, color) {
        run("keys" + targetArg() + " --key " + (key + 1) + " --color " + shellQuote(color));
    }
    function setAllKeys(color) { run("keys" + targetArg() + " --all " + shellQuote(color)); }
    function setOption(name, value) { run("option " + name + " " + shellQuote(value)); }
    function editKeys(app) {
        // Use the same native activation as the task manager, across all desktops
        // and activities. This also works for an editor started before an upgrade.
        for (var row = 0; row < tasks.count; ++row) {
            var index = tasks.index(row, 0);
            var appId = String(tasks.data(index, TaskManager.AbstractTasksModel.AppId) || "");
            if (appId === "io.github.notlatif.ksdcx.editor" || appId === "sdcx-keypad-editor") {
                root.expanded = false;
                tasks.requestActivate(index);
                return;
            }
        }
        var path = codePath().replace(/sdcx_keypad\.py$/, "sdcx_keypad_editor.py");
        var target = app ? " --app " + shellQuote(app.id) : connected ? " --profile " + (info.profile + 1) : "";
        runShell("kstart --desktopfile io.github.notlatif.ksdcx.editor -- python3 " + shellQuote(path) + target + " --rotation " + Plasmoid.configuration.keyRotation
                 + " --next-shortcut " + shellQuote(Plasmoid.configuration.nextShortcut)
                 + " --prev-shortcut " + shellQuote(Plasmoid.configuration.prevShortcut) + " >/dev/null 2>&1 &");
    }
    function startService() {
        runShell("systemctl --user start sdcx-keypad.service # " + Date.now());
        actionError = "";
    }
    function statusLine() {
        if (!info) return i18n("Reading keypad…");
        if (!serviceUp) return i18n("Background service is not running.");
        if (info.pauseReason === "manual") return i18n("Paused");
        if (!connected) return info.error || i18n("Keypad not connected");
        if (activeApp) return i18n("%1 · app slot, profile %2", activeApp.name, info.profile + 1);
        return i18n("Profile %1 of %2", info.profile + 1, info.count);
    }

    Plasmoid.title: i18n("Keypad Profiles")
    Plasmoid.icon: "input-keyboard"
    toolTipMainText: activeApp ? i18n("Keypad · %1", activeApp.name)
        : connected ? i18n("Keypad · profile %1", info.profile + 1) : i18n("Keypad")
    toolTipSubText: statusLine() + (connected && context && context.light
        ? "\n" + i18n("Lighting: %1", context.light.modeName) : "")
        + (connected ? "\n" + i18n("Scroll or middle-click to change profile") : "")
    preferredRepresentation: Plasmoid.formFactor === PlasmaCore.Types.Planar ? fullRepresentation : compactRepresentation

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: i18n("Next Profile")
            icon.name: "go-next"
            enabled: root.connected
            onTriggered: root.step(1)
        },
        PlasmaCore.Action {
            text: i18n("Previous Profile")
            icon.name: "go-previous"
            enabled: root.connected
            onTriggered: root.step(-1)
        },
        PlasmaCore.Action {
            text: i18n("Window-aware")
            icon.name: "window"
            checkable: true
            checked: root.serviceUp && !!root.info.appsEnabled
            enabled: root.connected && root.hasApps
            onTriggered: root.setWindowAware(checked)
        },
        PlasmaCore.Action {
            text: i18n("Open editor…")
            icon.name: "input-keyboard"
            enabled: root.serviceUp
            onTriggered: root.editKeys(root.activeApp)
        }
    ]

    Plasma5Support.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        onNewData: function(sourceName, data) {
            disconnectSource(sourceName);
            var isStatus = sourceName === root.statusCommand;
            var isClient = sourceName.indexOf(root.codePath()) !== -1;
            if (isStatus) root.polling = false;
            else if (isClient) root.pendingActions = Math.max(0, root.pendingActions - 1);
            if (!isClient) { Qt.callLater(root.refresh); return; }
            try {
                var result = JSON.parse(data.stdout);
                if (result.version !== 2) throw new Error("schema");  // sdcx_keypad.SCHEMA
                root.info = result;
                if (result.requestError) root.actionError = result.requestError;
                // The service forgets the window when it restarts: tell it again.
                var w = result.window;
                if (result.service && root.lastWindow && (!w || w.appId !== root.lastWindow.appId
                        || Number(w.pid) !== Number(root.lastWindow.pid)) && Date.now() - root.sentAt > 3000)
                    root.sendContext(root.lastWindow);
            } catch (error) {
                if (!isStatus) root.actionError = (data.stderr || "").trim().split("\n").pop() || i18n("Command failed");
                else root.info = { version: 1, service: false, error: i18n("Cannot run the keypad helper (python3).") };
            }
        }
    }
    TaskManager.TasksModel {
        id: tasks
        filterByVirtualDesktop: false
        filterByScreen: false
        filterByActivity: false
        groupMode: TaskManager.TasksModel.GroupDisabled
        onActiveTaskChanged: root.trackWindow()
        onDataChanged: function(topLeft, bottomRight, roles) {
            var row = tasks.activeTask.row;
            if (tasks.activeTask.valid && row >= topLeft.row && row <= bottomRight.row) root.trackWindow();
        }
    }
    Timer {
        interval: Plasmoid.configuration.refreshMs
        repeat: true
        running: true
        onTriggered: root.refresh()
    }
    Connections {
        target: Plasmoid.configuration
        function onNextShortcutChanged() { root.run("shortcut next " + root.shellQuote(Plasmoid.configuration.nextShortcut)); }
        function onPrevShortcutChanged() { root.run("shortcut prev " + root.shellQuote(Plasmoid.configuration.prevShortcut)); }
    }
    function syncShortcuts() {
        if (!serviceUp) return;
        if (info.nextShortcut !== Plasmoid.configuration.nextShortcut) setOption("nextShortcut", Plasmoid.configuration.nextShortcut);
        if (info.prevShortcut !== Plasmoid.configuration.prevShortcut) setOption("prevShortcut", Plasmoid.configuration.prevShortcut);
    }
    onServiceUpChanged: if (serviceUp) syncShortcuts()
    Component.onCompleted: {
        // Carry over the old 180° toggle to the 90°-step rotation.
        if (Plasmoid.configuration.rotateKeys) {
            Plasmoid.configuration.keyRotation = 180;
            Plasmoid.configuration.rotateKeys = false;
        }
        refresh();
        trackWindow();
    }

    compactRepresentation: Item {
        id: compact
        Layout.minimumWidth: root.vertical ? 0 : Kirigami.Units.iconSizes.small
        Layout.minimumHeight: root.vertical ? Kirigami.Units.iconSizes.small : 0
        Layout.preferredWidth: root.vertical ? Kirigami.Units.iconSizes.medium : height
        Layout.preferredHeight: root.vertical ? width : Kirigami.Units.iconSizes.medium
        Layout.maximumWidth: root.vertical ? Infinity : height
        Layout.maximumHeight: root.vertical ? width : Infinity

        ProfileBadge {
            anchors.centerIn: parent
            width: Math.min(parent.width, parent.height) - 2
            height: width
            text: root.profileText
            iconSource: root.activeApp ? root.activeApp.icon : ""
            accent: root.context && root.context.light && root.context.light.mode !== 0 ? root.context.light.color : ""
            dim: !root.connected
            paused: root.paused
        }
        property real wheelDelta: 0
        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.LeftButton | Qt.MiddleButton
            cursorShape: Qt.PointingHandCursor
            onClicked: function(mouse) {
                if (mouse.button === Qt.MiddleButton) { if (root.connected) root.step(1); }
                else root.expanded = !root.expanded;
            }
            onWheel: function(wheel) {
                if (!Plasmoid.configuration.wheelSwitches || !root.connected) return;
                compact.wheelDelta += wheel.angleDelta.y;
                if (Math.abs(compact.wheelDelta) >= 120) {
                    root.step(compact.wheelDelta > 0 ? -1 : 1);
                    compact.wheelDelta = 0;
                }
            }
        }
        Accessible.role: Accessible.Button
        Accessible.name: root.toolTipMainText + "\n" + root.statusLine()
        Accessible.onPressAction: root.expanded = !root.expanded
        activeFocusOnTab: true
        Keys.onSpacePressed: root.expanded = !root.expanded
        Keys.onReturnPressed: root.expanded = !root.expanded
    }

    fullRepresentation: FullRepresentation { applet: root }
}
