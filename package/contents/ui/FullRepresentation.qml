import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: full
    required property var applet
    readonly property var info: applet.info
    readonly property bool ready: applet.connected && !applet.paused
    // Lighting target: the active app rule, else the active profile.
    readonly property var profile: applet.context
    readonly property var light: profile && profile.light ? profile.light : (info && info.device ? info.device.light : null)
    readonly property int profileIndex: applet.connected ? info.profile : -1

    Layout.minimumWidth: Kirigami.Units.gridUnit * 22
    Layout.preferredWidth: Kirigami.Units.gridUnit * 26
    Layout.minimumHeight: Kirigami.Units.gridUnit * 20
    Layout.preferredHeight: Math.min(Kirigami.Units.gridUnit * 44, content.implicitHeight + header.implicitHeight + Kirigami.Units.gridUnit * 3)
    spacing: Kirigami.Units.smallSpacing


    RowLayout {
        id: header
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.largeSpacing
        ProfileBadge {
            Layout.preferredWidth: Kirigami.Units.iconSizes.large
            Layout.preferredHeight: Kirigami.Units.iconSizes.large
            text: full.applet.profileText
            iconSource: full.applet.activeApp ? full.applet.activeApp.icon : ""
            accent: full.light && full.light.mode !== 0 && full.profile && full.profile.light ? full.light.color : ""
            dim: !full.applet.connected
            paused: full.applet.paused
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 0
            Kirigami.Heading { text: full.info && full.info.connected && full.info.device ? full.info.device.name : i18n("No device"); level: 2 }
            QQC2.Label {
                Layout.fillWidth: true
                text: full.applet.statusLine() + (full.info && full.info.firmware ? " · " + i18n("firmware %1", full.info.firmware) : "")
                wrapMode: Text.WordWrap
                opacity: 0.7
            }
        }
        QQC2.ToolButton {
            visible: full.applet.serviceUp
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

            QQC2.Label {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                visible: !!full.info && !!full.info.device
                text: full.info && full.info.device && full.info.device.tested ? i18n("Hardware tested: HCY-K012") : i18n("Untested device: <a href=\"https://github.com/NotLatif/kSDCX-Widget/issues/new?template=device.md\">report problems on GitHub</a>. Only HCY-K012 has been tested on hardware.")
                textFormat: Text.StyledText
                onLinkActivated: link => Qt.openUrlExternally(link)
                wrapMode: Text.WordWrap
                font: Kirigami.Theme.smallFont
            }
            QQC2.Label {
                Layout.leftMargin: Kirigami.Units.largeSpacing
                visible: !!full.info && !!full.info.device && !!(full.info.device.workMode || full.info.device.linkStatus || full.info.device.battery)
                text: full.info && full.info.device ? i18n("Mode %1 · Link %2 · Battery %3%", full.info.device.workMode || 0, full.info.device.linkStatus || 0, full.info.device.battery || 0) : ""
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
                            readonly property bool appSlot: !!modelData.slotReserved && full.applet.hasApps
                            text: String(modelData.index + 1)
                            icon.name: appSlot ? "window" : ""
                            checkable: true
                            checked: full.profileIndex === modelData.index
                            highlighted: checked
                            enabled: appSlot || modelData.allowed
                            font.bold: checked
                            onClicked: { checked = Qt.binding(function() { return full.profileIndex === modelData.index; }); full.applet.pickProfile(modelData); }
                            QQC2.ToolTip.text: appSlot ? i18n("Profile %1 · app slot: click to turn window-aware on and load the matching app", modelData.index + 1)
                                : (full.info.appsEnabled && full.applet.hasApps ? i18n("Profile %1 (turns window-aware off)", modelData.index + 1) : i18n("Profile %1", modelData.index + 1))
                                  + (modelData.hasLight ? " · " + modelData.light.modeName : "")
                            QQC2.ToolTip.visible: hovered
                        }
                    }
                    Repeater {
                        model: full.info && full.info.profiles ? full.info.profiles : []
                        QQC2.CheckBox {
                            required property var modelData
                            Layout.alignment: Qt.AlignHCenter
                            checked: modelData.allowed
                            enabled: !modelData.slot
                            onToggled: full.applet.toggleAllowed(modelData.index, checked)
                            QQC2.ToolTip.text: modelData.slot ? i18n("App slot: in the cycle while window-aware is on")
                                : i18n("Include profile %1 when switching profiles (keypad key, scroll, Next/Previous)", modelData.index + 1)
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
                text: full.applet.hasApps
                    ? i18n("Ticked profiles form the cycle. Picking a profile here turns window-aware off; the app slot (window icon) turns it back on.")
                    : i18n("Ticked profiles form the cycle. If the keypad's profile key lands on an unticked profile, it is skipped immediately.")
                wrapMode: Text.WordWrap
                font: Kirigami.Theme.smallFont
                opacity: 0.7
            }

            Kirigami.Separator { Layout.fillWidth: true }

            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                visible: full.applet.hasApps
                QQC2.Switch {
                    text: i18n("Window-aware")
                    checked: !!full.info && !!full.info.appsEnabled
                    enabled: full.ready
                    onToggled: { full.applet.setWindowAware(checked); checked = Qt.binding(function() { return !!full.info && !!full.info.appsEnabled; }); }
                    QQC2.ToolTip.text: i18n("Load each app's keymap and lighting into the app slot while its window has focus")
                    QQC2.ToolTip.visible: hovered
                }
                Item { Layout.fillWidth: true }
                QQC2.Label {
                    visible: !!full.info && !!full.info.appsEnabled && !!full.info.rulesPaused
                    text: i18n("paused for this window")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                visible: !!full.applet.activeApp || !!full.info && !!full.info.lockedApp
                Kirigami.Icon {
                    source: full.applet.activeApp ? full.applet.activeApp.icon : ""
                    Layout.preferredWidth: Kirigami.Units.iconSizes.medium
                    Layout.preferredHeight: Kirigami.Units.iconSizes.medium
                }
                QQC2.Label {
                    Layout.fillWidth: true
                    text: full.info && full.info.lockedApp
                        ? i18n("Locked: %1", ((full.info.apps || []).find(function(a) { return a.id === full.info.lockedApp; }) || {}).name || "")
                        : full.applet.activeApp ? i18n("Active: %1", full.applet.activeApp.name) : ""
                    elide: Text.ElideRight
                }
                QQC2.ToolButton {
                    enabled: full.applet.serviceUp && (!!full.info.lockedApp || full.ready)
                    icon.name: full.info && full.info.lockedApp ? "object-locked" : "object-unlocked"
                    checkable: true
                    checked: !!full.info && !!full.info.lockedApp
                    text: checked ? i18n("Unlock app") : i18n("Lock keypad to this app")
                    display: QQC2.AbstractButton.IconOnly
                    Accessible.name: text
                    QQC2.ToolTip.text: text
                    QQC2.ToolTip.visible: hovered
                    onClicked: full.applet.toggleAppLock()
                }
            }
            QQC2.Button {
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.bottomMargin: Kirigami.Units.largeSpacing
                text: i18n("Open editor…")
                icon.name: "document-edit"
                onClicked: full.applet.editKeys(full.applet.activeApp)
            }
        }
    }
}
