import QtQuick
import QtCore
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami

Kirigami.FormLayout {
    property alias cfg_refreshMs: refresh.value
    property alias cfg_wheelSwitches: wheel.checked
    property alias cfg_openChrome: openChrome.checked
    property alias cfg_port: port.value
    property alias cfg_siteDir: siteDir.text
    property alias cfg_chromeCommand: chrome.text

    QQC2.SpinBox {
        id: refresh
        Kirigami.FormData.label: i18n("Refresh every (ms):")
        from: 300
        to: 10000
        stepSize: 100
    }
    QQC2.Button {
        Kirigami.FormData.label: i18n("Saved profiles:")
        text: i18n("Open config folder")
        icon.name: "folder-open"
        onClicked: Qt.openUrlExternally(StandardPaths.writableLocation(StandardPaths.GenericConfigLocation) + "/sdcx-keypad")
        QQC2.ToolTip.text: i18n("~/.config/sdcx-keypad: config.json holds every profile's lighting and key colours")
        QQC2.ToolTip.visible: hovered
    }
    QQC2.CheckBox {
        id: wheel
        Kirigami.FormData.label: i18n("Panel icon:")
        text: i18n("Scroll to change profile")
    }
    Kirigami.Separator { Kirigami.FormData.isSection: true; Kirigami.FormData.label: i18n("Web configurator") }
    QQC2.CheckBox {
        id: openChrome
        text: i18n("Open Chrome when starting it")
    }
    QQC2.SpinBox {
        id: port
        Kirigami.FormData.label: i18n("Local port:")
        from: 1024
        to: 65535
        textFromValue: function(value) { return String(value); }
    }
    QQC2.TextField {
        id: siteDir
        Kirigami.FormData.label: i18n("Configurator folder:")
        Layout.minimumWidth: Kirigami.Units.gridUnit * 20
    }
    QQC2.TextField {
        id: chrome
        Kirigami.FormData.label: i18n("Chrome command:")
        placeholderText: "flatpak run com.google.Chrome"
    }
    QQC2.Label {
        text: i18n("The URL is added after the command. Chrome remembers WebHID permission per port, so changing the port asks for the keypad again.")
        wrapMode: Text.WordWrap
        Layout.maximumWidth: Kirigami.Units.gridUnit * 24
        opacity: 0.7
    }
}
