import QtQuick
import QtQuick.Layouts
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid
import org.kde.plasma.plasma5support as Plasma5Support
import org.kde.kirigami as Kirigami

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
    readonly property bool webRunning: serviceUp && !!info.web && !!info.web.running
    readonly property var active: connected ? info.profiles[info.profile] : null
    readonly property string profileText: connected ? String(info.profile + 1) : "–"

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
    function step(delta) { run(delta > 0 ? "next" : "prev"); }
    function setAllowed(list) { run("allow " + shellQuote(list.length ? list.map(function(p) { return p + 1; }).join(",") : "all")); }
    function toggleAllowed(index, on) {
        var list = [];
        for (var i = 0; i < info.profiles.length; i++) {
            var inCycle = i === index ? on : info.profiles[i].allowed;
            if (inCycle) list.push(i);
        }
        if (!list.length) { actionError = i18n("At least one profile must stay in the cycle."); return; }
        setAllowed(list.length === info.profiles.length ? [] : list);
    }
    function setLight(index, field, value) {
        var arg = field === "mono" ? (value ? 1 : 0) : value;
        run("light" + profileArg(index) + " --" + field + " " + shellQuote(arg));
    }
    function setKey(index, key, color) {
        run("keys" + profileArg(index) + " --key " + (key + 1) + " --color " + shellQuote(color));
    }
    function setAllKeys(index, color) { run("keys" + profileArg(index) + " --all " + shellQuote(color)); }
    function setOption(name, value) { run("option " + name + " " + shellQuote(value)); }
    function startWeb() { run("web start" + (Plasmoid.configuration.openChrome ? " --chrome" : "")); }
    function stopWeb() { run("web stop"); }
    function openWeb() { run("web open"); }
    function startService() {
        runShell("systemctl --user start sdcx-keypad.service # " + Date.now());
        actionError = "";
    }
    function pushSettings() {
        if (!serviceUp) return;
        var c = Plasmoid.configuration;
        if (info.web.port !== c.port) setOption("port", c.port);
        if (info.web.siteDir !== c.siteDir) setOption("siteDir", c.siteDir);
        if (info.web.chromeCommand !== c.chromeCommand) setOption("chromeCommand", c.chromeCommand);
    }

    function statusLine() {
        if (!info) return i18n("Reading keypad…");
        if (!serviceUp) return i18n("Background service is not running.");
        if (info.pauseReason === "web") return i18n("Paused: web configurator open");
        if (info.pauseReason === "manual") return i18n("Paused");
        if (!connected) return info.error || i18n("Keypad not connected");
        return i18n("Profile %1 of %2", info.profile + 1, info.count);
    }

    Plasmoid.title: i18n("Keypad Profiles")
    Plasmoid.icon: "input-keyboard"
    toolTipMainText: connected ? i18n("Keypad · profile %1", info.profile + 1) : i18n("Keypad")
    toolTipSubText: statusLine() + (connected && active && active.light
        ? "\n" + i18n("Lighting: %1", active.light.modeName) : "")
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
            text: root.webRunning ? i18n("Stop Web Configurator") : i18n("Start Web Configurator")
            icon.name: root.webRunning ? "media-playback-stop" : "internet-web-browser"
            enabled: root.serviceUp
            onTriggered: root.webRunning ? root.stopWeb() : root.startWeb()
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
                if (result.version !== 1) throw new Error("schema");
                root.info = result;
                if (result.requestError) root.actionError = result.requestError;
            } catch (error) {
                if (!isStatus) root.actionError = (data.stderr || "").trim().split("\n").pop() || i18n("Command failed");
                else root.info = { version: 1, service: false, error: i18n("Cannot run the keypad helper (python3).") };
            }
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
        function onPortChanged() { root.pushSettings(); }
        function onSiteDirChanged() { root.pushSettings(); }
        function onChromeCommandChanged() { root.pushSettings(); }
        function onNextShortcutChanged() { root.run("shortcut next " + root.shellQuote(Plasmoid.configuration.nextShortcut)); }
        function onPrevShortcutChanged() { root.run("shortcut prev " + root.shellQuote(Plasmoid.configuration.prevShortcut)); }
    }
    property bool settingsPushed: false
    onServiceUpChanged: if (serviceUp && !settingsPushed) { settingsPushed = true; pushSettings(); }
    Component.onCompleted: {
        // Carry over the old 180° toggle to the 90°-step rotation.
        if (Plasmoid.configuration.rotateKeys) {
            Plasmoid.configuration.keyRotation = 180;
            Plasmoid.configuration.rotateKeys = false;
        }
        refresh();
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
            accent: root.active && root.active.light && root.active.light.mode !== 0 ? root.active.light.color : ""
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
