import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import QtQuick.Dialogs
import org.kde.kirigami as Kirigami
import org.kde.kwindowsystem as KWindowSystem
import org.kde.kquickcontrols as KQuickControls

Kirigami.ApplicationWindow {
    id: window
    width: 1240
    height: 800
    minimumWidth: 1160
    minimumHeight: 640
    visible: true
    title: (device.name || qsTr("Keypad")) + qsTr(" · Editor")
    // Standard desktop launchers supply the Wayland token or X11 user timestamp.
    // KWindowSystem delegates desktop/activity handling and focus policy to KWin.
    Connections {
        target: typeof editorActivation !== "undefined" ? editorActivation : null
        function onRequested(token, startupId) {
            if (window.visibility === Window.Minimized) window.showNormal();
            else window.show();
            if (token) KWindowSystem.KWindowSystem.setCurrentXdgActivationToken(token);
            var timestamp = /_TIME(\d+)/.exec(startupId);
            window.raise();
            KWindowSystem.KWindowSystem.activateWindow(window, timestamp ? Number(timestamp[1]) : 0);
        }
    }
    menuBar: QQC2.MenuBar {
        QQC2.Menu {
            title: qsTr("&File")
            QQC2.Action {
                text: qsTr("&Export All…")
                icon.name: "document-export"
                shortcut: "Ctrl+E"
                enabled: !editor.busy && !!device.id
                onTriggered: window.unreadProfiles.length && info.connected && !info.paused ? exportAllConfirm.open() : exportAllDialog.open()
            }
            QQC2.Action {
                text: qsTr("&Import…")
                icon.name: "document-import"
                shortcut: StandardKey.Open
                enabled: !editor.busy && !!device.id
                onTriggered: importDialog.open()
            }
            QQC2.MenuSeparator {}
            QQC2.Action {
                text: qsTr("Export Keymaps Only (JSON)…")
                enabled: !editor.busy && !!device.id
                onTriggered: exportDialog.open()
            }
            QQC2.MenuSeparator {}
            QQC2.Action {
                text: qsTr("Open Settings &Folder")
                icon.name: "folder-open"
                enabled: !!device.settingsFolder
                onTriggered: editor.openSettingsFolder()
            }
            QQC2.MenuSeparator {}
            QQC2.Action {
                text: qsTr("&Close Window")
                icon.name: "window-close"
                shortcut: StandardKey.Close
                onTriggered: window.close()
            }
            QQC2.Action {
                text: qsTr("&Quit")
                icon.name: "application-exit"
                shortcut: StandardKey.Quit
                onTriggered: Qt.quit()
            }
        }
        QQC2.Menu {
            title: qsTr("&Help")
            QQC2.Action {
                text: qsTr("Report a &Problem…")
                icon.name: "tools-report-bug"
                onTriggered: Qt.openUrlExternally("https://github.com/NotLatif/kSDCX-Widget/issues/new?template=device.md")
            }
            QQC2.Action {
                text: qsTr("Project &Website")
                icon.name: "internet-services"
                onTriggered: Qt.openUrlExternally("https://github.com/NotLatif/kSDCX-Widget")
            }
        }
    }
    property int rotation: initialRotation
    property bool lightingMode: false
    property bool macroMode: false
    readonly property var selectedRecord: editor.target.app
        ? apps.find(function(a) { return a.id === editor.target.app; })
        : profiles.find(function(p) { return p.index === editor.target.profile; })
    readonly property var light: (selectedRecord && selectedRecord.light) || (info.device || {}).light || ({mode: 0, brightness: 4, speed: 2, mono: false, color: "#ffffff"})
    readonly property var colors: (selectedRecord && selectedRecord.keys) || (info.device || {}).keys || Array(device.ledSlots || 0).fill("#ffffff")
    readonly property bool hasDefault: apps.some(function(a) { return !!a.default; })
    property int colorKey: -2
    function pickColor(key) {
        colorKey = key;
        colorPicker.selectedColor = key === -2 ? light.color : colors[Math.max(0, key)];
        colorPicker.open();
    }
    ColorDialog {
        id: colorPicker
        title: qsTr("Choose colour")
        onAccepted: {
            var c = selectedColor;
            var hex = "#" + [c.r, c.g, c.b].map(function(v) { return ("0" + Math.round(v * 255).toString(16)).slice(-2); }).join("");
            if (window.colorKey === -2) editor.setLight("color", hex);
            else editor.setColor(window.colorKey, hex);
        }
    }
    property int selectedSlot: 0
    property string kind: "disabled"
    property string value: ""
    property bool dirty: false
    property bool detecting: false
    property string detectKey: ""
    readonly property var info: editor.state
    readonly property var profiles: info.profiles || []
    readonly property var device: info.device || ({})
    readonly property var layoutKeys: device.layout || []
    readonly property var modes: device.modes || []
    readonly property var effect: modes.find(function(m) { return m.value === window.light.mode; }) || ({})
    readonly property int keymapLength: 4 * (device.slots || 0)
    function baseRect(k) {
        // Keep the tested pad's established upright orientation.
        return device.tested ? {x: k.y, y: k.x, w: k.h, h: k.w} : k;
    }
    readonly property var bounds: {
        var keys = layoutKeys.map(baseRect);
        if (!keys.length) return {x: 0, y: 0, w: 1, h: 1};
        var x = Math.min.apply(null, keys.map(function(k) { return k.x; }));
        var y = Math.min.apply(null, keys.map(function(k) { return k.y; }));
        return {x: x, y: y,
            w: Math.max.apply(null, keys.map(function(k) { return k.x + k.w; })) - x,
            h: Math.max.apply(null, keys.map(function(k) { return k.y + k.h; })) - y};
    }
    function keyRect(key) {
        var k = baseRect(key);
        // Mirror the shared layout to match the physical keys, before rotation.
        // Keep each key's slot so bindings and colours follow its new position.
        var x = bounds.w - (k.x - bounds.x) - k.w, y = k.y - bounds.y;
        if (rotation === 90) return {x: bounds.h - y - k.h, y: x, w: k.h, h: k.w};
        if (rotation === 180) return {x: bounds.w - x - k.w, y: bounds.h - y - k.h, w: k.w, h: k.h};
        if (rotation === 270) return {x: y, y: bounds.w - x - k.w, w: k.h, h: k.w};
        return {x: x, y: y, w: k.w, h: k.h};
    }
    property var apps: []
    property var expandedApps: ({})
    readonly property bool available: keymapLength > 0 && editor.keymap.length === keymapLength
    readonly property var kinds: ["shortcut", "macro", "media", "mouse", "wheel", "system", "profile_switch", "disabled", "unknown"]
    readonly property var kindNames: [qsTr("Shortcut"), qsTr("Macro"), qsTr("Media"), qsTr("Mouse button"), qsTr("Mouse wheel"), qsTr("System"), qsTr("Profile switch"), qsTr("Nothing"), qsTr("Existing binding (read only)")]
    readonly property var choices: editor.choices[kind] || (kind === "wheel" ? ["up", "down"] : [])
    readonly property bool hasExit: editor.keymap.length !== keymapLength || info.nextShortcut === undefined || editor.hasExit(selectedSlot, kind, value)
    readonly property var targets: {
        var result = [];
        profiles.forEach(function(p) { if (window.lightingMode ? (p.hasLight || p.hasKeys) : p.hasKeymap) result.push({name: qsTr("Profile %1").arg(p.index + 1), target: {profile: p.index}}); });
        apps.forEach(function(a) { if (window.lightingMode ? (a.hasLight || a.hasKeys) : a.hasKeymap) result.push({name: a.name, target: {app: a.id}}); });
        return result;
    }
    readonly property var macroChoice: {
        try { return kind === "macro" ? JSON.parse(value) : {index: 0, mode: 0, count: 1}; }
        catch (e) { return {index: 0, mode: 0, count: 1}; }
    }
    function setMacroChoice(index, mode, count) {
        value = JSON.stringify({index: index, mode: mode, count: count});
        dirty = true;
    }
    function revert() {
        var binding = editor.binding(selectedSlot);
        kind = binding.kind;
        value = binding.value;
        shortcut.text = value;
        dirty = false;
    }
    function selectSlot(slot) { selectedSlot = slot; revert(); }
    function windowKey() { var w = info.window || {}; return (w.appId || "") + "|" + (w.pid || 0); }
    Connections {
        target: editor
        function onMapChanged() { window.revert(); }
        function onChanged() {
            if (!modes.length) window.lightingMode = false;
            if (window.selectedSlot >= (device.slots || 0)) window.selectedSlot = 0;
            var incoming = info.apps || [];
            if (JSON.stringify(incoming) !== JSON.stringify(window.apps)) window.apps = incoming;
            if (window.detecting && window.windowKey() !== window.detectKey && info.window && info.window.appId) {
                window.detecting = false;
                window.showNormal();
                Qt.callLater(editor.addWindow);
            }
        }
    }
    QtObject {
        id: appletAdapter
        readonly property bool connected: !!info.connected
        readonly property bool paused: !!info.paused
        readonly property var activeApp: info.activeApp
        readonly property var info: window.info
        function shellQuote(v) { return "'" + String(v).replace(/'/g, "'\\''") + "'"; }
        function appArgs(app) { return " --id " + shellQuote(app.id); }
        function run(command) { editor.run(command); }
        function editKeys(app) { editor.selectApp(app.id); }
    }
    FileDialog {
        id: exportDialog
        title: qsTr("Export known keymaps")
        currentFolder: "file://" + (device.settingsFolder || "") + "/backups"
        fileMode: FileDialog.SaveFile
        nameFilters: ["JSON files (*.json)"]
        defaultSuffix: "json"
        onAccepted: editor.exportFile(selectedFile)
    }
    readonly property var unreadProfiles: profiles.filter(function(p) { return !p.hasKeymap; }).map(function(p) { return p.index + 1; })
    FileDialog {
        id: exportAllDialog
        title: qsTr("Export everything")
        currentFolder: "file://" + (device.settingsFolder || "") + "/backups"
        selectedFile: currentFolder + "/" + (device.id || "keypad") + "-" + new Date().toISOString().slice(0, 10) + ".tar.gz"
        fileMode: FileDialog.SaveFile
        nameFilters: [qsTr("Keypad exports (*.tar.gz)")]
        onAccepted: editor.exportAll(selectedFile)
    }
    FileDialog {
        id: importDialog
        title: qsTr("Import")
        currentFolder: "file://" + (device.settingsFolder || "") + "/backups"
        fileMode: FileDialog.OpenFile
        nameFilters: [qsTr("Keypad exports (*.tar.gz)"), qsTr("Older keymap backups (*.json)")]
        onAccepted: {
            var result = editor.inspectImport(selectedFile);
            if (!result.ok) { importError.subtitle = result.error; importError.open(); return; }
            if (result.legacy) { legacyImportConfirm.open(); return; }
            importConfirm.summary = result;
            importConfirm.open();
        }
    }
    Kirigami.PromptDialog {
        id: importError
        title: qsTr("Cannot import this file")
        standardButtons: Kirigami.Dialog.Ok
    }
    Kirigami.Dialog {
        id: importConfirm
        property var summary: ({})
        title: qsTr("Replace all current data?")
        preferredWidth: Kirigami.Units.gridUnit * 30
        padding: Kirigami.Units.largeSpacing
        standardButtons: Kirigami.Dialog.Cancel
        customFooterActions: [
            Kirigami.Action {
                text: qsTr("Replace and Import")
                icon.name: "document-import"
                onTriggered: { importConfirm.close(); editor.importAll(); }
            }
        ]
        ColumnLayout {
            spacing: Kirigami.Units.largeSpacing
            Kirigami.InlineMessage {
                Layout.fillWidth: true
                visible: true
                type: Kirigami.MessageType.Warning
                text: qsTr("<b>Everything currently saved for %1 will be lost</b> and replaced by this export: profile keymaps (written to the pad), profile lighting, all apps and Default, the profile cycle, the app slot, and shared macros when included in the export.").arg(device.name || device.id)
            }
            QQC2.Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("Export from %1 (%2): %3 profile keymaps, %4 apps.")
                    .arg(importConfirm.summary.deviceName || importConfirm.summary.device || "?")
                    .arg((importConfirm.summary.created || "").slice(0, 16).replace("T", " "))
                    .arg(importConfirm.summary.profiles || 0).arg(importConfirm.summary.apps || 0)
            }
            QQC2.Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("A copy of the current data is saved first to:\n%1/temp/before-import.tar.gz\nThe next import replaces that copy, so keep it elsewhere if you need it. Import it from File → Import to go back.").arg(device.settingsFolder || "")
            }
            QQC2.Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                opacity: 0.7
                text: qsTr("The pad switches through its profiles while their keymaps are written and checked. The keypad must be connected.")
            }
        }
    }
    Kirigami.PromptDialog {
        id: legacyImportConfirm
        title: qsTr("Import an older keymap backup?")
        standardButtons: Kirigami.Dialog.Ok | Kirigami.Dialog.Cancel
        subtitle: qsTr("This JSON backup only has keymaps. It writes the backed-up profiles to the pad and merges apps by id; nothing else changes. Restore the app slot first if the backup includes it.")
        onAccepted: editor.importFile(importDialog.selectedFile)
    }
    Kirigami.PromptDialog {
        id: exportAllConfirm
        title: qsTr("Read unread profiles first?")
        standardButtons: Kirigami.Dialog.Ok | Kirigami.Dialog.Cancel
        subtitle: qsTr("Profiles %1 have not been read yet. To export them, the pad switches to each one, reads it and comes back.").arg(window.unreadProfiles.join(", "))
        onAccepted: exportAllDialog.open()
    }
    QQC2.Dialog {
        id: copyConfirm
        width: 540
        anchors.centerIn: parent
        title: window.lightingMode ? qsTr("Replace this target’s lighting?") : qsTr("Replace this target’s whole keymap?")
        standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel
        modal: true
        QQC2.Label { text: window.lightingMode ? qsTr("The effect and all key colours will be copied to the selected target.") : qsTr("All %1 slots, including existing macros and reserved slots, will be copied.").arg(device.slots || 0) }
        onAccepted: editor.copyFrom(JSON.stringify(targets[copySource.currentIndex].target), window.lightingMode)
    }

    pageStack.initialPage: Kirigami.Page {
        id: editorPage
        titleDelegate: Item {
            Layout.fillWidth: true
            Layout.preferredWidth: editorPage.width
            implicitHeight: Math.max(pageHeading.implicitHeight, hardwareStatus.implicitHeight, macroButton.implicitHeight)
            Kirigami.Heading {
                id: pageHeading
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                width: Math.max(0, (hardwareStatus.visible ? hardwareStatus.x : macroButton.x) - Kirigami.Units.largeSpacing)
                text: editorPage.title
                elide: Text.ElideRight
                level: 2
            }
            QQC2.Label {
                id: hardwareStatus
                anchors.verticalCenter: parent.verticalCenter
                x: parent.mapFromItem(editorPage, editorPage.width / 2, 0).x - width / 2
                visible: !!device.id
                text: (device.name || device.id || "") + " · " + (device.tested ? qsTr("Tested") : qsTr("Untested"))
                color: device.tested ? Kirigami.Theme.positiveTextColor : Kirigami.Theme.neutralTextColor
                QQC2.ToolTip.text: device.tested ? qsTr("Tested on hardware") : qsTr("This model has not been tested on hardware")
                QQC2.ToolTip.visible: statusHover.hovered
                HoverHandler { id: statusHover }
            }
            QQC2.ToolButton {
                id: macroButton
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                text: window.macroMode ? qsTr("Back to Key Bindings") : qsTr("Macros")
                icon.name: window.macroMode ? "go-previous" : "configure-shortcuts"
                display: QQC2.AbstractButton.TextBesideIcon
                enabled: !editor.busy
                onClicked: {
                    window.macroMode = !window.macroMode;
                    if (window.macroMode && !editor.macros.length) editor.readMacros();
                }
            }
        }
        title: window.macroMode ? qsTr("Macros · shared by every profile") : (window.selectedRecord && window.selectedRecord.name ? window.selectedRecord.name : qsTr("Profile %1").arg((editor.target.profile || 0) + 1)) + (window.lightingMode ? qsTr(" · Lighting") : qsTr(" · Key bindings"))
        ColumnLayout {
            anchors.fill: parent
            Kirigami.InlineMessage {
                Layout.fillWidth: true
                visible: editor.error.length > 0
                text: editor.error
                type: Kirigami.MessageType.Error
                actions: [
                    Kirigami.Action {
                        text: qsTr("Dismiss")
                        icon.name: "dialog-close"
                        onTriggered: editor.clearError()
                    }
                ]
            }
            Kirigami.InlineMessage {
                Layout.fillWidth: true
                visible: !!info.foreign || !!info.paused || (!info.connected && !!info.service)
                text: info.foreign ? qsTr("Another program is using the pad: %1. Close it before editing.").arg(info.foreign)
                    : info.paused ? qsTr("The service is paused.") : qsTr("Pad disconnected. Stored app keymaps can still be edited.")
                type: Kirigami.MessageType.Warning
            }
            QQC2.Label { visible: editor.message.length > 0; text: editor.message }
            MacroEditor {
                visible: window.macroMode
                Layout.fillWidth: true
                Layout.fillHeight: true
            }
            RowLayout {
                visible: !window.macroMode
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: Kirigami.Units.largeSpacing
                QQC2.ScrollView {
                    Layout.preferredWidth: 350
                    Layout.fillHeight: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: parent.width
                        enabled: !editor.busy
                        Kirigami.Heading { text: qsTr("Profiles"); level: 3 }
                        Repeater {
                            model: profiles
                            RowLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                QQC2.CheckBox {
                                    checked: modelData.allowed
                                    enabled: !modelData.slot
                                    onToggled: editor.allowed(modelData.index, checked)
                                    Accessible.name: qsTr("Profile %1 in cycle").arg(modelData.index + 1)
                                    QQC2.ToolTip.text: modelData.slot ? qsTr("App slot: in the cycle while window-aware is on. Landing on it loads the matching app.")
                                        : qsTr("Include profile %1 when switching profiles").arg(modelData.index + 1)
                                    QQC2.ToolTip.visible: hovered
                                }
                                QQC2.Button {
                                    Layout.fillWidth: true
                                    text: qsTr("Profile %1").arg(modelData.index + 1) + (info.profile === modelData.index ? " ●" : "") + (modelData.slot ? qsTr(" · app slot") : "")
                                    highlighted: editor.target.profile === modelData.index
                                    onClicked: editor.selectProfile(modelData.index)
                                }
                            }
                        }
                        Kirigami.Separator { Layout.fillWidth: true }
                        Kirigami.Heading { text: qsTr("Apps"); level: 3 }
                        QQC2.Switch {
                            text: qsTr("Window-aware")
                            checked: !!info.appsEnabled
                            onToggled: editor.option("appsEnabled", checked)
                        }
                        RowLayout {
                            QQC2.Button {
                                text: qsTr("Add current window")
                                enabled: !!info.window && !!info.window.appId
                                onClicked: editor.addWindow()
                            }
                            QQC2.Button {
                                text: window.detecting ? qsTr("Cancel detect") : qsTr("Detect…")
                                onClicked: {
                                    if (window.detecting) { window.detecting = false; return; }
                                    window.detectKey = window.windowKey();
                                    window.detecting = true;
                                    window.showMinimized();
                                }
                            }
                        }
                        QQC2.Button {
                            text: qsTr("Add default")
                            visible: !window.hasDefault
                            onClicked: editor.addDefault()
                        }
                        QQC2.Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            text: window.detecting ? qsTr("Focus a different window to add it. Keep the Plasma widget running for window detection.")
                                : qsTr("Window detection uses the Plasma widget's focused window.")
                            opacity: 0.7
                        }
                        Repeater {
                            model: window.apps
                            AppRow {
                                required property var modelData
                                Layout.fillWidth: true
                                applet: appletAdapter
                                app: modelData
                                total: window.apps.length
                                expanded: !!window.expandedApps[app.id]
                                onExpandedChanged: window.expandedApps[app.id] = expanded
                            }
                        }
                        RowLayout {
                            QQC2.Label { text: qsTr("App slot:") }
                            QQC2.SpinBox {
                                from: 1; to: info.count || 6
                                value: (info.appSlot === undefined ? 5 : info.appSlot) + 1
                                onValueModified: editor.option("appSlot", value - 1)
                            }
                        }
                        QQC2.Button {
                            text: qsTr("Restore slot keymap")
                            enabled: (info.slotBackups || []).indexOf(info.appSlot) >= 0
                            onClicked: editor.restoreSlot()
                        }
                    }
                }
                Kirigami.Separator { Layout.fillHeight: true }
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    RowLayout {
                        Layout.fillWidth: true
                        QQC2.Button {
                            text: window.lightingMode ? qsTr("Switch to key bindings") : qsTr("Switch to lighting")
                            icon.name: window.lightingMode ? "input-keyboard" : "color-picker"
                            visible: modes.length > 0
                            onClicked: window.lightingMode = !window.lightingMode
                        }
                        QQC2.ToolButton {
                            visible: !!editor.target.app || !!info.lockedApp
                            enabled: !editor.busy && (!!info.lockedApp || (!!info.connected && !info.paused))
                            icon.name: info.lockedApp ? "object-locked" : "object-unlocked"
                            checkable: true
                            checked: !!info.lockedApp
                            text: info.lockedApp ? qsTr("Unlock app") : qsTr("Lock keypad to this app")
                            display: QQC2.AbstractButton.IconOnly
                            Accessible.name: text
                            QQC2.ToolTip.text: text
                            QQC2.ToolTip.visible: hovered
                            onClicked: editor.setAppLocked(!info.lockedApp)
                        }
                        QQC2.Label {
                            Layout.fillWidth: true
                            visible: !!info.lockedApp
                            text: qsTr("Locked to %1").arg((window.apps.find(function(a) { return a.id === info.lockedApp; }) || {}).name || "")
                            elide: Text.ElideRight
                        }
                    }
                    QQC2.Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: editor.target.app ? qsTr("Editing this app’s stored bindings and lighting. Changes reach the pad only while it is active. Default is used when no app matches; all apps share one firmware profile to avoid profile-switch flashes.")
                            : window.lightingMode ? qsTr("Lighting saves to this profile. It is applied when this profile is active.") : qsTr("Applying a key activates this profile. Choose a key or a dial target below.")
                    }
                    QQC2.Label {
                        Layout.fillWidth: true
                        visible: !available && !window.lightingMode
                        wrapMode: Text.WordWrap
                        text: keymapLength === 0 ? qsTr("The vendor layout has no addressable key indices. Key editing is unavailable.") : qsTr("No cached keymap. Read this profile from the pad, or copy a known keymap here.")
                    }
                    QQC2.Button {
                        text: qsTr("Activate and read profile")
                        visible: !editor.target.app && !window.lightingMode
                        enabled: !editor.busy && !!info.connected && keymapLength > 0
                        onClicked: editor.readProfile()
                    }
                    RowLayout {
                        QQC2.Button {
                            text: qsTr("Rotate 90°")
                            onClicked: window.rotation = (window.rotation + 90) % 360
                        }
                        QQC2.Label { text: window.rotation + "°" }
                    }
                    Item {
                        id: pad
                        Layout.fillWidth: true
                        Layout.preferredHeight: grid.height * fit
                        // The vendor coordinates come from a product photo: keys sit far apart.
                        // Empty space between key columns/rows shrinks to one small gap, and a
                        // typical key is drawn at the editor's usual 98×70 px.
                        readonly property real gap: Kirigami.Units.smallSpacing - 1
                        readonly property var grid: {
                            var rects = layoutKeys.map(function(k) { return window.keyRect(k); });
                            if (!rects.length) return {keys: [], width: 0, height: 0};
                            function median(values) { values.sort(function(a, b) { return a - b; }); return values[Math.floor(values.length / 2)]; }
                            // 1 px inset on every side (below) keeps touching keys apart: 100×72 → 98×70.
                            var sx = 100 / Math.max(0.01, median(rects.map(function(r) { return r.w; })));
                            var sy = 72 / Math.max(0.01, median(rects.map(function(r) { return r.h; })));
                            function axis(start, size, scale) {
                                // Merge the spans keys cover; uncovered space between them becomes one gap.
                                var spans = rects.map(function(r) { return [r[start], r[start] + r[size]]; }).sort(function(a, b) { return a[0] - b[0]; });
                                var segments = [];
                                spans.forEach(function(s) {
                                    var last = segments[segments.length - 1];
                                    if (last && s[0] <= last[1] + 0.001) last[1] = Math.max(last[1], s[1]);
                                    else segments.push([s[0], s[1]]);
                                });
                                var offset = 0;
                                segments.forEach(function(seg) { seg.push(offset); offset += (seg[1] - seg[0]) * scale + pad.gap; });
                                return {segments: segments, length: offset - pad.gap, at: function(v) {
                                    var seg = segments.find(function(s) { return v >= s[0] - 0.001 && v <= s[1] + 0.001; }) || segments[0];
                                    return seg[2] + (v - seg[0]) * scale;
                                }};
                            }
                            var ax = axis("x", "w", sx), ay = axis("y", "h", sy);
                            return {width: ax.length, height: ay.length, keys: rects.map(function(r) {
                                var x = ax.at(r.x), y = ay.at(r.y);
                                return {x: x, y: y, w: ax.at(r.x + r.w) - x, h: ay.at(r.y + r.h) - y};
                            })};
                        }
                        // Shrink only when a big layout (a full keyboard) doesn't fit the width.
                        readonly property real fit: grid.width > 0 ? Math.min(1, width / grid.width) : 1
                        enabled: (window.lightingMode || available) && !editor.busy
                        Repeater {
                            model: layoutKeys
                            QQC2.Button {
                                required property var modelData
                                required property int index
                                readonly property int slot: modelData.index
                                readonly property var rect: pad.grid.keys[index] || {x: 0, y: 0, w: 0, h: 0}
                                x: (pad.width - pad.grid.width * pad.fit) / 2 + rect.x * pad.fit + 1
                                y: rect.y * pad.fit + 1
                                width: Math.max(1, rect.w * pad.fit - 2)
                                height: Math.max(1, rect.h * pad.fit - 2)
                                text: "K" + (slot + 1) + (window.lightingMode ? "" : "\n" + (editor.labels[slot] || "–"))
                                background: Rectangle {
                                    radius: Kirigami.Units.cornerRadius
                                    color: window.lightingMode ? (window.colors[parent.slot] || "#ffffff") : Kirigami.Theme.backgroundColor
                                    border.width: parent.highlighted ? 2 : 1
                                    border.color: parent.highlighted ? Kirigami.Theme.highlightColor : Kirigami.Theme.disabledTextColor
                                }
                                contentItem: QQC2.Label {
                                    text: parent.text
                                    elide: Text.ElideRight
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                    color: window.lightingMode ? (Qt.color(window.colors[parent.slot] || "#ffffff").hslLightness > 0.5 ? "#111111" : "#ffffff") : Kirigami.Theme.textColor
                                }
                                highlighted: selectedSlot === slot
                                onClicked: window.lightingMode ? window.pickColor(slot) : window.selectSlot(slot)
                            }
                        }
                    }
                    Repeater {
                        model: device.dials || []
                        ColumnLayout {
                            id: dial
                            visible: !window.lightingMode
                            required property var modelData
                            required property int index
                            Layout.alignment: Qt.AlignHCenter
                            QQC2.Label { text: qsTr("Dial %1").arg(dial.index + 1); Layout.alignment: Qt.AlignHCenter }
                            RowLayout {
                                enabled: available && !editor.busy
                                Repeater {
                                    model: [dial.modelData.ccw, dial.modelData.press, dial.modelData.cw]
                                    QQC2.Button {
                                        required property int modelData
                                        required property int index
                                        Layout.preferredWidth: 110
                                        text: ["◀", qsTr("Press"), "▶"][index] + "\n" + (editor.labels[modelData] || "–")
                                        highlighted: selectedSlot === modelData
                                        onClicked: window.selectSlot(modelData)
                                    }
                                }
                            }
                        }
                    }
                    Item { Layout.fillHeight: true }
                    RowLayout {
                        Layout.fillWidth: true
                        QQC2.ComboBox { id: copySource; Layout.fillWidth: true; model: targets; textRole: "name" }
                        QQC2.Button {
                            text: qsTr("Read and Copy here")
                            enabled: !editor.busy && targets.length > 0 && (window.lightingMode || keymapLength > 0)
                            onClicked: copyConfirm.open()
                        }
                    }
                    QQC2.Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        opacity: 0.7
                        text: qsTr("Back up or restore everything from File → Export All / Import. Shared macro definitions and names are included in Export All.")
                    }
                }
                Kirigami.Separator { Layout.fillHeight: true }
                ColumnLayout {
                    visible: window.lightingMode
                    Layout.preferredWidth: 290
                    Layout.fillHeight: true
                    enabled: !editor.busy
                    Kirigami.Heading { text: qsTr("Lighting"); level: 3 }
                    QQC2.Label { text: qsTr("Effect") }
                    QQC2.ComboBox {
                        Layout.fillWidth: true
                        model: modes
                        textRole: "name"
                        currentIndex: modes.findIndex(function(m) { return m.value === window.light.mode; })
                        onActivated: function(index) { editor.setLight("mode", modes[index].value); }
                    }
                    QQC2.Label { visible: !!effect.brightness; text: qsTr("Brightness") }
                    LevelSlider { visible: !!effect.brightness; level: window.light.brightness; onCommitted: function(value) { editor.setLight("brightness", value); } }
                    QQC2.Label { visible: !!effect.speed; text: qsTr("Speed") }
                    LevelSlider { visible: !!effect.speed; level: window.light.speed; onCommitted: function(value) { editor.setLight("speed", value); } }
                    RowLayout {
                        visible: !!effect.direction
                        QQC2.Label { text: qsTr("Direction") }
                        QQC2.SpinBox { from: 0; to: 255; value: window.light.direction || 0; onValueModified: editor.setLight("direction", value) }
                    }
                    RowLayout {
                        visible: !!effect.color
                        QQC2.CheckBox {
                            text: qsTr("Single colour")
                            checked: !!window.light.mono
                            onToggled: editor.setLight("mono", checked)
                        }
                        Swatch { color: window.light.color; label: qsTr("Effect colour"); onActivated: window.pickColor(-2) }
                    }
                    QQC2.Button { text: qsTr("Set all keys…"); onClicked: window.pickColor(-1) }
                    QQC2.Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: qsTr("Click a key to set its colour. Changes save immediately to the selected app or profile, independently of other apps.")
                    }
                    QQC2.Button { text: qsTr("Save keypad’s current lighting"); enabled: !!info.connected && !info.paused; onClicked: editor.lightingAction("capture") }
                    QQC2.Button { text: qsTr("Forget saved lighting"); enabled: !!window.selectedRecord && (window.selectedRecord.hasLight || window.selectedRecord.hasKeys); onClicked: editor.lightingAction("forget") }
                    QQC2.CheckBox { text: qsTr("Apply saved lighting automatically"); checked: !!info.autoApply; onToggled: editor.option("autoApply", checked) }
                    QQC2.CheckBox { text: qsTr("Save lighting changed on the keypad"); checked: !!info.followPad; onToggled: editor.option("followPad", checked) }
                    Item { Layout.fillHeight: true }
                }
                ColumnLayout {
                    visible: !window.lightingMode
                    Layout.preferredWidth: 260
                    Layout.fillHeight: true
                    enabled: available && !editor.busy
                    Kirigami.Heading { text: qsTr("Slot %1").arg(selectedSlot + 1); level: 3 }
                    QQC2.Label { text: editor.labels[selectedSlot] || "–"; Layout.fillWidth: true; wrapMode: Text.Wrap }
                    QQC2.ComboBox {
                        Layout.fillWidth: true
                        model: kindNames
                        currentIndex: kinds.indexOf(kind)
                        onActivated: function(index) {
                            window.kind = kinds[index];
                            window.value = kind === "macro" ? JSON.stringify({index: 0, mode: 0, count: 1}) : kind === "shortcut" ? "" : choices.length ? choices[0] : "";
                            shortcut.text = window.value;
                            window.dirty = true;
                        }
                    }
                    QQC2.ComboBox {
                        Layout.fillWidth: true
                        visible: kind === "macro"
                        // 16 and 17 aren't pad macros: the editor writes the widget's next/previous
                        // profile shortcut to the key instead (see Configure → Profile Shortcuts).
                        model: (info.macroNames || []).map(function(name, i) { return "M" + i + " · " + name; })
                            .concat([qsTr("Next profile"), qsTr("Previous profile")])
                        currentIndex: window.macroChoice.index
                        onActivated: function(index) { window.setMacroChoice(index, window.macroChoice.mode, window.macroChoice.count); }
                    }
                    QQC2.ComboBox {
                        Layout.fillWidth: true
                        visible: kind === "macro" && window.macroChoice.index < 16
                        model: [qsTr("Play N times"), qsTr("Repeat while held"), qsTr("Repeat until any key"), qsTr("Repeat until pressed again")]
                        currentIndex: window.macroChoice.mode
                        onActivated: function(index) { window.setMacroChoice(window.macroChoice.index, index, window.macroChoice.count); }
                    }
                    QQC2.SpinBox {
                        visible: kind === "macro" && window.macroChoice.index < 16 && window.macroChoice.mode === 0
                        from: 1; to: 255; editable: true
                        value: window.macroChoice.count
                        onValueModified: window.setMacroChoice(window.macroChoice.index, window.macroChoice.mode, value)
                    }
                    QQC2.Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        opacity: 0.7
                        visible: kind === "macro" && window.macroChoice.index >= 16
                        text: qsTr("Sends the widget's %1 shortcut (%2). Set it in the widget's Configure → Profile Shortcuts.")
                            .arg(window.macroChoice.index === 16 ? qsTr("next-profile") : qsTr("previous-profile"))
                            .arg((window.macroChoice.index === 16 ? info.nextShortcut : info.prevShortcut) || qsTr("not set"))
                    }
                    // KDE's shortcut recorder, as in System Settings. Conflicts with global
                    // shortcuts are expected here (a pad key may send one on purpose).
                    KQuickControls.KeySequenceItem {
                        id: capture
                        Layout.fillWidth: true
                        visible: kind === "shortcut"
                        keySequence: kind === "shortcut" ? window.value : ""
                        modifierlessAllowed: true
                        multiKeyShortcutsAllowed: false
                        showCancelButton: true
                        checkForConflictsAgainst: KQuickControls.ShortcutType.None
                        onKeySequenceModified: {
                            var result = editor.fromSequence(keySequence);
                            if (!result) { keySequence = Qt.binding(function() { return kind === "shortcut" ? window.value : ""; }); return; }
                            shortcut.text = result;
                            window.value = result;
                            window.dirty = true;
                            keySequence = Qt.binding(function() { return kind === "shortcut" ? window.value : ""; });
                        }
                    }
                    QQC2.TextField {
                        id: shortcut
                        Layout.fillWidth: true
                        visible: kind === "shortcut"
                        placeholderText: qsTr("Or type it, e.g. Shift+7 or Ctrl+Alt+F12")
                        onTextEdited: { window.value = text; window.dirty = true; }
                    }
                    QQC2.ComboBox {
                        Layout.fillWidth: true
                        visible: choices.length > 0
                        model: choices
                        currentIndex: choices.indexOf(value)
                        onActivated: function(index) { window.value = choices[index]; window.dirty = true; }
                    }
                    QQC2.Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        visible: kind === "unknown"
                        text: qsTr("This binding is preserved. Choose another type to replace it.")
                    }
                    Kirigami.InlineMessage {
                        Layout.fillWidth: true
                        visible: !hasExit
                        type: Kirigami.MessageType.Warning
                        text: qsTr("No profile-switch key or configured next-profile shortcut remains. You will need the widget to leave this profile.")
                    }
                    RowLayout {
                        QQC2.Button {
                            text: qsTr("Apply")
                            enabled: dirty && kind !== "unknown"
                            onClicked: editor.applyKey(selectedSlot, kind, value)
                        }
                        QQC2.Button { text: qsTr("Revert"); enabled: dirty; onClicked: window.revert() }
                    }
                    QQC2.Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        opacity: 0.7
                        text: qsTr("Selecting another key or target discards the unapplied edit.")
                    }
                    Item { Layout.fillHeight: true }
                    QQC2.BusyIndicator { running: editor.busy; visible: running }
                }
            }
        }
    }
}
