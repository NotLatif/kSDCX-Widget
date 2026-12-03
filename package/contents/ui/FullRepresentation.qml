import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Dialogs
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid

ColumnLayout {
    id: full
    required property var applet
    readonly property var info: applet.info
    readonly property bool ready: applet.connected && !applet.paused
    readonly property var profile: applet.active
    // Saved record for the active profile, else what the keypad shows right now.
    readonly property var light: profile && profile.light ? profile.light : (info && info.device ? info.device.light : null)
    readonly property var keys: profile && profile.keys ? profile.keys : (info && info.device ? info.device.keys : null)
    readonly property int profileIndex: applet.connected ? info.profile : -1

    Layout.minimumWidth: Kirigami.Units.gridUnit * 22
    Layout.preferredWidth: Kirigami.Units.gridUnit * 26
    Layout.minimumHeight: Kirigami.Units.gridUnit * 20
    Layout.preferredHeight: Math.min(Kirigami.Units.gridUnit * 44, content.implicitHeight + header.implicitHeight + Kirigami.Units.gridUnit * 3)
    spacing: Kirigami.Units.smallSpacing

    // Colour picker shared by the main colour and the key swatches.
    property string pickTarget: ""   // "main", "all" or a key index
    ColorDialog {
        id: colorDialog
        title: i18n("Choose colour")
        onAccepted: {
            var c = selectedColor;
            var hex = "#" + [c.r, c.g, c.b].map(function(v) { return ("0" + Math.round(v * 255).toString(16)).slice(-2); }).join("");
            if (full.pickTarget === "main") full.applet.setLight(full.profileIndex, "color", hex);
            else if (full.pickTarget === "all") full.applet.setAllKeys(full.profileIndex, hex);
            else full.applet.setKey(full.profileIndex, Number(full.pickTarget), hex);
        }
    }
    function pick(target, initial) {
        pickTarget = String(target);
        colorDialog.selectedColor = initial || "#ffffff";
        colorDialog.open();
    }

    RowLayout {
        id: header
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.largeSpacing
        ProfileBadge {
            Layout.preferredWidth: Kirigami.Units.iconSizes.large
            Layout.preferredHeight: Kirigami.Units.iconSizes.large
            text: full.applet.profileText
            accent: full.light && full.light.mode !== 0 && full.profile && full.profile.light ? full.light.color : ""
            dim: !full.applet.connected
            paused: full.applet.paused
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 0
            Kirigami.Heading { text: i18n("Keypad Profiles"); level: 2 }
            QQC2.Label {
                Layout.fillWidth: true
                text: full.applet.statusLine() + (full.info && full.info.firmware ? " · " + i18n("firmware %1", full.info.firmware) : "")
                wrapMode: Text.WordWrap
                opacity: 0.7
            }
        }
        QQC2.ToolButton {
            visible: full.applet.serviceUp && full.info.pauseReason !== "web"
            icon.name: full.applet.paused ? "media-playback-start" : "media-playback-pause"
            text: full.applet.paused ? i18n("Resume") : i18n("Pause")
            display: QQC2.AbstractButton.IconOnly
            QQC2.ToolTip.text: full.applet.paused ? i18n("Resume keypad control") : i18n("Pause keypad control (release the keypad)")
            QQC2.ToolTip.visible: hovered
            onClicked: full.applet.run(full.applet.paused ? "resume" : "pause")
            Accessible.name: text
        }
    }

    QQC2.ScrollView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        contentWidth: availableWidth
        ColumnLayout {
            id: content
            width: parent.width
            spacing: Kirigami.Units.largeSpacing

            Kirigami.InlineMessage {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                visible: !!full.info && !full.applet.serviceUp
                type: Kirigami.MessageType.Warning
                text: full.info && full.info.error ? full.info.error : i18n("Background service is not running.")
                actions: [
                    Kirigami.Action {
                        text: i18n("Start service")
                        icon.name: "media-playback-start"
                        onTriggered: full.applet.startService()
                    }
                ]
            }
            Kirigami.InlineMessage {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                visible: text !== ""
                type: Kirigami.MessageType.Error
                text: full.applet.actionError
                    || (full.applet.serviceUp && !full.applet.paused && !full.applet.connected ? full.info.error : "")
            }

            Kirigami.InlineMessage {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                visible: text !== ""
                type: Kirigami.MessageType.Warning
                text: !full.applet.serviceUp ? ""
                    : full.info.foreign ? i18n("%1 is also using the keypad (probably a configurator tab). Close it, or profile lighting can be overwritten.", full.info.foreign)
                    : (full.info.warning || "")
            }

            // ---------------------------------------------------------------- profiles
            Kirigami.Heading {
                Layout.leftMargin: Kirigami.Units.largeSpacing
                text: i18n("Profiles"); level: 4
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                enabled: full.ready
                QQC2.ToolButton {
                    icon.name: "go-previous"
                    text: i18n("Previous profile")
                    display: QQC2.AbstractButton.IconOnly
                    QQC2.ToolTip.text: text
                    QQC2.ToolTip.visible: hovered
                    onClicked: full.applet.step(-1)
                }
                GridLayout {
                    Layout.fillWidth: true
                    columns: full.info && full.info.profiles ? full.info.profiles.length : 1
                    rowSpacing: 0
                    columnSpacing: Kirigami.Units.smallSpacing
                    Repeater {
                        model: full.info && full.info.profiles ? full.info.profiles : []
                        QQC2.Button {
                            required property var modelData
                            Layout.fillWidth: true
                            Layout.minimumWidth: Kirigami.Units.gridUnit * 2
                            text: String(modelData.index + 1)
                            checkable: true
                            checked: full.profileIndex === modelData.index
                            highlighted: checked
                            enabled: modelData.allowed
                            font.bold: checked
                            onClicked: { checked = Qt.binding(function() { return full.profileIndex === modelData.index; }); full.applet.setProfile(modelData.index); }
                            QQC2.ToolTip.text: modelData.hasLight ? i18n("Profile %1 · %2", modelData.index + 1, modelData.light.modeName) : i18n("Profile %1 · no saved lighting", modelData.index + 1)
                            QQC2.ToolTip.visible: hovered
                        }
                    }
                    Repeater {
                        model: full.info && full.info.profiles ? full.info.profiles : []
                        QQC2.CheckBox {
                            required property var modelData
                            Layout.alignment: Qt.AlignHCenter
                            checked: modelData.allowed
                            onToggled: full.applet.toggleAllowed(modelData.index, checked)
                            QQC2.ToolTip.text: i18n("Include profile %1 when switching profiles (keypad key, scroll, Next/Previous)", modelData.index + 1)
                            QQC2.ToolTip.visible: hovered
                            Accessible.name: i18n("Profile %1 in cycle", modelData.index + 1)
                        }
                    }
                }
                QQC2.ToolButton {
                    icon.name: "go-next"
                    text: i18n("Next profile")
                    display: QQC2.AbstractButton.IconOnly
                    QQC2.ToolTip.text: text
                    QQC2.ToolTip.visible: hovered
                    onClicked: full.applet.step(1)
                }
            }
            QQC2.Label {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                text: i18n("Ticked profiles form the cycle. If the keypad's profile key lands on an unticked profile, it is skipped immediately.")
                wrapMode: Text.WordWrap
                font: Kirigami.Theme.smallFont
                opacity: 0.7
            }

            Kirigami.Separator { Layout.fillWidth: true }

            // ---------------------------------------------------------------- lighting
            Kirigami.Heading {
                Layout.leftMargin: Kirigami.Units.largeSpacing
                level: 4
                text: full.applet.connected ? i18n("Lighting · profile %1", full.profileIndex + 1) : i18n("Lighting")
            }
            QQC2.Label {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                visible: full.applet.connected
                wrapMode: Text.WordWrap
                font: Kirigami.Theme.smallFont
                opacity: 0.7
                text: full.profile && full.profile.hasLight
                    ? i18n("Saved for this profile; applied whenever it becomes active.")
                    : i18n("Nothing saved yet: showing the keypad's current lighting. Any change below saves it to this profile.")
            }

            Kirigami.FormLayout {
                Layout.fillWidth: true
                enabled: full.ready && !!full.light
                QQC2.ComboBox {
                    id: modeBox
                    Kirigami.FormData.label: i18n("Effect:")
                    model: full.info && full.info.modes ? full.info.modes : []
                    currentIndex: full.light ? full.light.mode : 0
                    onActivated: function(index) { full.applet.setLight(full.profileIndex, "mode", index); }
                }
                LevelSlider {
                    Kirigami.FormData.label: i18n("Brightness:")
                    level: full.light ? full.light.brightness : 0
                    onCommitted: function(value) { full.applet.setLight(full.profileIndex, "brightness", value); }
                }
                LevelSlider {
                    Kirigami.FormData.label: i18n("Speed:")
                    level: full.light ? full.light.speed : 0
                    onCommitted: function(value) { full.applet.setLight(full.profileIndex, "speed", value); }
                }
                RowLayout {
                    Kirigami.FormData.label: i18n("Colour:")
                    QQC2.CheckBox {
                        text: i18n("Single colour")
                        checked: !!full.light && !!full.light.mono
                        onToggled: full.applet.setLight(full.profileIndex, "mono", checked)
                        QQC2.ToolTip.text: i18n("Use one colour for the effect instead of the key colours")
                        QQC2.ToolTip.visible: hovered
                    }
                    Swatch {
                        color: full.light ? full.light.color : "transparent"
                        label: i18n("Effect colour")
                        onActivated: full.pick("main", full.light.color)
                    }
                }
            }

            QQC2.Label {
                Layout.leftMargin: Kirigami.Units.largeSpacing
                text: i18n("Key colours")
                font.bold: true
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.largeSpacing
                enabled: full.ready && !!full.keys
                // Physical layout: 3 columns x 4 rows; key index = column * 4 + row.
                // The grid can be turned in 90° steps to match how the pad sits on the desk.
                GridLayout {
                    id: keyGrid
                    readonly property int rotation: Plasmoid.configuration.keyRotation
                    readonly property bool sideways: rotation === 90 || rotation === 270
                    columns: sideways ? 4 : 3
                    rowSpacing: Kirigami.Units.smallSpacing
                    columnSpacing: Kirigami.Units.smallSpacing
                    Repeater {
                        model: 12
                        Swatch {
                            required property int index
                            // Position in the displayed (rotated) grid ...
                            readonly property int shownRow: Math.floor(index / keyGrid.columns)
                            readonly property int shownColumn: index % keyGrid.columns
                            // ... mapped back to the physical key (rotation is clockwise).
                            readonly property int row: keyGrid.rotation === 90 ? 3 - shownColumn
                                : keyGrid.rotation === 180 ? 3 - shownRow
                                : keyGrid.rotation === 270 ? shownColumn : shownRow
                            readonly property int column: keyGrid.rotation === 90 ? shownRow
                                : keyGrid.rotation === 180 ? 2 - shownColumn
                                : keyGrid.rotation === 270 ? 2 - shownRow : shownColumn
                            readonly property int key: column * 4 + row
                            size: Kirigami.Units.gridUnit * 2
                            color: full.keys ? full.keys[key] : "transparent"
                            label: i18n("Key %1", key + 1)
                            onActivated: full.pick(key, full.keys[key])
                        }
                    }
                }
                ColumnLayout {
                    Layout.alignment: Qt.AlignTop
                    QQC2.Button {
                        text: i18n("Rotate 90°")
                        icon.name: "object-rotate-right"
                        onClicked: Plasmoid.configuration.keyRotation = (Plasmoid.configuration.keyRotation + 90) % 360
                        QQC2.ToolTip.text: i18n("Turn the key grid clockwise to match your keypad (now %1°)", Plasmoid.configuration.keyRotation)
                        QQC2.ToolTip.visible: hovered
                    }
                    QQC2.Button {
                        text: i18n("Set all keys…")
                        icon.name: "color-picker"
                        onClicked: full.pick("all", full.keys ? full.keys[0] : "#ffffff")
                    }
                    QQC2.Label {
                        Layout.maximumWidth: Kirigami.Units.gridUnit * 11
                        text: i18n("Used by effects when “Single colour” is off, and by User light.")
                        wrapMode: Text.WordWrap
                        font: Kirigami.Theme.smallFont
                        opacity: 0.7
                    }
                }
            }

            Flow {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing
                enabled: full.ready
                QQC2.Button {
                    text: i18n("Save keypad's lighting")
                    icon.name: "document-save"
                    onClicked: full.applet.run("capture")
                    QQC2.ToolTip.text: i18n("Store what the keypad shows now as this profile's lighting")
                    QQC2.ToolTip.visible: hovered
                }
                QQC2.Button {
                    text: i18n("Copy to all profiles")
                    icon.name: "edit-copy"
                    enabled: !!full.profile && !!full.profile.hasLight
                    onClicked: full.applet.run("copy-to-all" + full.applet.profileArg(full.profileIndex))
                }
                QQC2.Button {
                    text: i18n("Forget")
                    icon.name: "edit-delete"
                    enabled: !!full.profile && !!(full.profile.hasLight || full.profile.hasKeys)
                    onClicked: full.applet.run("forget" + full.applet.profileArg(full.profileIndex))
                    QQC2.ToolTip.text: i18n("Delete this profile's saved lighting (the keypad keeps its current lighting)")
                    QQC2.ToolTip.visible: hovered
                }
            }
            ColumnLayout {
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                enabled: full.applet.serviceUp
                spacing: 0
                QQC2.CheckBox {
                    text: i18n("Apply saved lighting when the profile changes")
                    checked: !!full.info && !!full.info.autoApply
                    onToggled: full.applet.setOption("autoApply", checked)
                }
                QQC2.CheckBox {
                    text: i18n("Save lighting changed on the keypad or in the web configurator")
                    checked: !!full.info && !!full.info.followPad
                    onToggled: full.applet.setOption("followPad", checked)
                }
            }

            Kirigami.Separator { Layout.fillWidth: true }

            // ---------------------------------------------------------------- web configurator
            Kirigami.Heading {
                Layout.leftMargin: Kirigami.Units.largeSpacing
                text: i18n("Web configurator"); level: 4
            }
            QQC2.Label {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                wrapMode: Text.WordWrap
                text: full.applet.webRunning
                    ? i18n("Running at %1. Keypad control is paused until you stop it.", full.info.web.url)
                    : i18n("Stopped. Use it for key mappings and macros; keypad control pauses while it runs.")
            }
            Flow {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                Layout.bottomMargin: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing
                enabled: full.applet.serviceUp
                QQC2.Button {
                    visible: !full.applet.webRunning
                    text: Plasmoid.configuration.openChrome ? i18n("Start and open in Chrome") : i18n("Start")
                    icon.name: "media-playback-start"
                    onClicked: full.applet.startWeb()
                }
                QQC2.Button {
                    visible: full.applet.webRunning
                    text: i18n("Open in Chrome")
                    icon.name: "internet-web-browser"
                    onClicked: full.applet.openWeb()
                }
                QQC2.Button {
                    visible: full.applet.webRunning
                    text: i18n("Stop")
                    icon.name: "media-playback-stop"
                    onClicked: full.applet.stopWeb()
                }
            }
        }
    }
}
