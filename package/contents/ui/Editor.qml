import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import QtQuick.Dialogs
import org.kde.kirigami as Kirigami
import org.kde.kwindowsystem as KWindowSystem

Kirigami.ApplicationWindow {
    id: window
    width: 1240
    height: 800
    minimumWidth: 1160
    minimumHeight: 640
    visible: true
    title: qsTr("Keypad Editor")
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
    property int rotation: initialRotation
    property bool lightingMode: false
    readonly property var selectedRecord: editor.target.app
        ? apps.find(function(a) { return a.id === editor.target.app; })
        : profiles.find(function(p) { return p.index === editor.target.profile; })
    readonly property var light: (selectedRecord && selectedRecord.light) || (info.device || {}).light || ({mode: 0, brightness: 4, speed: 2, mono: false, color: "#ffffff"})
    readonly property var colors: (selectedRecord && selectedRecord.keys) || (info.device || {}).keys || Array(12).fill("#ffffff")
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
    property var apps: []
    property var expandedApps: ({})
    readonly property bool available: editor.keymap.length === 92
    readonly property var kinds: ["shortcut", "media", "mouse", "wheel", "system", "profile_switch", "disabled", "unknown"]
    readonly property var kindNames: [qsTr("Shortcut"), qsTr("Media"), qsTr("Mouse button"), qsTr("Mouse wheel"), qsTr("System"), qsTr("Profile switch"), qsTr("Nothing"), qsTr("Existing binding (read only)")]
    readonly property var choices: editor.choices[kind] || (kind === "wheel" ? ["up", "down"] : [])
    readonly property bool hasExit: editor.keymap.length !== 92 || info.nextShortcut === undefined || editor.hasExit(selectedSlot, kind, value)
    readonly property var targets: {
        var result = [];
        profiles.forEach(function(p) { if (window.lightingMode ? (p.hasLight || p.hasKeys) : p.hasKeymap) result.push({name: qsTr("Profile %1").arg(p.index + 1), target: {profile: p.index}}); });
        apps.forEach(function(a) { if (window.lightingMode ? (a.hasLight || a.hasKeys) : a.hasKeymap) result.push({name: a.name, target: {app: a.id}}); });
        return result;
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
        fileMode: FileDialog.SaveFile
        nameFilters: ["JSON files (*.json)"]
        defaultSuffix: "json"
        onAccepted: editor.exportFile(selectedFile)
    }
    FileDialog {
        id: importDialog
        title: qsTr("Import keymaps (replaces matching profiles and apps)")
        fileMode: FileDialog.OpenFile
        nameFilters: ["JSON files (*.json)"]
        onAccepted: importConfirm.open()
    }
    QQC2.Dialog {
        id: importConfirm
        anchors.centerIn: parent
        title: qsTr("Import keymaps?")
        standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel
        modal: true
        QQC2.Label { text: qsTr("This writes backed-up profiles to the pad and merges apps by id.\nRestore the app slot first if the backup includes it.\nIf interrupted, earlier verified profile writes remain applied.") }
        onAccepted: editor.importFile(importDialog.selectedFile)
    }
    QQC2.Dialog {
        id: copyConfirm
        width: 540
        anchors.centerIn: parent
        title: window.lightingMode ? qsTr("Replace this target’s lighting?") : qsTr("Replace this target’s whole keymap?")
        standardButtons: QQC2.Dialog.Ok | QQC2.Dialog.Cancel
        modal: true
        QQC2.Label { text: window.lightingMode ? qsTr("The effect and all key colours will be copied to the selected target.") : qsTr("All 23 slots, including existing macros and reserved slots, will be copied.") }
        onAccepted: editor.copyFrom(JSON.stringify(targets[copySource.currentIndex].target), window.lightingMode)
    }

    pageStack.initialPage: Kirigami.Page {
        title: (window.selectedRecord && window.selectedRecord.name ? window.selectedRecord.name : qsTr("Profile %1").arg((editor.target.profile || 0) + 1)) + (window.lightingMode ? qsTr(" · Lighting") : qsTr(" · Key bindings"))
        ColumnLayout {
            anchors.fill: parent
            Kirigami.InlineMessage {
                Layout.fillWidth: true
                visible: editor.error.length > 0
                text: editor.error
                type: Kirigami.MessageType.Error
            }
            Kirigami.InlineMessage {
                Layout.fillWidth: true
                visible: !!info.foreign || !!info.paused || (!info.connected && !!info.service)
                text: info.foreign ? qsTr("Another program is using the pad: %1. Close it before editing.").arg(info.foreign)
                    : info.paused ? qsTr("The service is paused.") : qsTr("Pad disconnected. Stored app keymaps can still be edited.")
                type: Kirigami.MessageType.Warning
            }
            QQC2.Label { visible: editor.message.length > 0; text: editor.message }
            RowLayout {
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
                    QQC2.Button {
                        text: window.lightingMode ? qsTr("Switch to key bindings") : qsTr("Switch to lighting")
                        icon.name: window.lightingMode ? "input-keyboard" : "color-picker"
                        onClicked: window.lightingMode = !window.lightingMode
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
                        text: qsTr("No cached keymap. Read this profile from the pad, or copy a known keymap here.")
                    }
                    QQC2.Button {
                        text: qsTr("Activate and read profile")
                        visible: !editor.target.app && !window.lightingMode
                        enabled: !editor.busy && !!info.connected
                        onClicked: editor.readProfile()
                    }
                    RowLayout {
                        QQC2.Button {
                            text: qsTr("Rotate 90°")
                            onClicked: window.rotation = (window.rotation + 90) % 360
                        }
                        QQC2.Label { text: window.rotation + "°" }
                    }
                    GridLayout {
                        id: pad
                        Layout.alignment: Qt.AlignHCenter
                        columns: window.rotation === 90 || window.rotation === 270 ? 4 : 3
                        enabled: (window.lightingMode || available) && !editor.busy
                        Repeater {
                            model: 12
                            QQC2.Button {
                                required property int index
                                readonly property int shownRow: Math.floor(index / pad.columns)
                                readonly property int shownCol: index % pad.columns
                                readonly property int row: window.rotation === 90 ? 3 - shownCol : window.rotation === 180 ? 3 - shownRow : window.rotation === 270 ? shownCol : shownRow
                                readonly property int col: window.rotation === 90 ? shownRow : window.rotation === 180 ? 2 - shownCol : window.rotation === 270 ? 2 - shownRow : shownCol
                                readonly property int slot: col * 4 + row
                                Layout.preferredWidth: 98
                                Layout.preferredHeight: 70
                                text: "K" + (slot + 1) + (window.lightingMode ? "" : "\n" + (editor.labels[slot] || "–"))
                                background: Rectangle {
                                    radius: Kirigami.Units.cornerRadius
                                    color: window.lightingMode ? window.colors[parent.slot] : Kirigami.Theme.backgroundColor
                                    border.width: parent.highlighted ? 2 : 1
                                    border.color: parent.highlighted ? Kirigami.Theme.highlightColor : Kirigami.Theme.disabledTextColor
                                }
                                contentItem: QQC2.Label {
                                    text: parent.text
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                    color: window.lightingMode ? (Qt.color(window.colors[parent.slot]).hslLightness > 0.5 ? "#111111" : "#ffffff") : Kirigami.Theme.textColor
                                }
                                highlighted: selectedSlot === slot
                                onClicked: window.lightingMode ? window.pickColor(slot) : window.selectSlot(slot)
                            }
                        }
                    }
                    Repeater {
                        model: [[18, 16, 17], [21, 19, 20]]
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
                                    model: dial.modelData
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
                            text: qsTr("Copy here")
                            enabled: !editor.busy && targets.length > 0
                            onClicked: copyConfirm.open()
                        }
                    }
                    RowLayout {
                        enabled: !editor.busy
                        QQC2.Button { text: qsTr("Export…"); onClicked: exportDialog.open() }
                        QQC2.Button { text: qsTr("Import…"); onClicked: importDialog.open() }
                    }
                    QQC2.Label {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        opacity: 0.7
                        text: qsTr("Export includes profiles already read and all app rules. Visit unread profiles before backing up. Macros are preserved as references; their shared storage is not edited or backed up.")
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
                        model: info.modes || []
                        currentIndex: window.light.mode
                        onActivated: function(index) { editor.setLight("mode", index); }
                    }
                    QQC2.Label { text: qsTr("Brightness") }
                    LevelSlider { level: window.light.brightness; onCommitted: function(value) { editor.setLight("brightness", value); } }
                    QQC2.Label { text: qsTr("Speed") }
                    LevelSlider { level: window.light.speed; onCommitted: function(value) { editor.setLight("speed", value); } }
                    RowLayout {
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
                    Kirigami.Heading { text: selectedSlot < 12 ? qsTr("Key %1").arg(selectedSlot + 1) : qsTr("Dial target · slot %1").arg(selectedSlot + 1); level: 3 }
                    QQC2.Label { text: editor.labels[selectedSlot] || "–"; Layout.fillWidth: true; wrapMode: Text.Wrap }
                    QQC2.ComboBox {
                        Layout.fillWidth: true
                        model: kindNames
                        currentIndex: kinds.indexOf(kind)
                        onActivated: function(index) {
                            window.kind = kinds[index];
                            window.value = kind === "shortcut" ? "" : choices.length ? choices[0] : "";
                            shortcut.text = window.value;
                            window.dirty = true;
                        }
                    }
                    QQC2.TextField {
                        id: shortcut
                        Layout.fillWidth: true
                        visible: kind === "shortcut"
                        placeholderText: qsTr("Type Ctrl+C, or capture below")
                        onTextEdited: { window.value = text; window.dirty = true; }
                    }
                    QQC2.Button {
                        id: capture
                        property bool listening: false
                        visible: kind === "shortcut"
                        text: listening ? qsTr("Press a shortcut…") : qsTr("Capture shortcut")
                        onClicked: { listening = true; forceActiveFocus(); }
                        Keys.onPressed: function(event) {
                            if (!listening) return;
                            event.accepted = true;
                            if ([Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr].indexOf(event.key) >= 0) return;
                            var result = editor.capture(event.key, event.modifiers);
                            if (result) { shortcut.text = result; window.value = result; window.dirty = true; }
                            listening = false;
                        }
                        onActiveFocusChanged: if (!activeFocus) listening = false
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
                        text: qsTr("This binding is preserved. Choose another type to replace it. Macro editing is deferred.")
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
