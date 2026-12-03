import QtQuick
import QtCore
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami

Kirigami.FormLayout {
    property alias cfg_refreshMs: refresh.value
    property alias cfg_wheelSwitches: wheel.checked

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
        QQC2.ToolTip.text: i18n("~/.config/sdcx-keypad: config.json holds profile and app lighting, keymaps and slot backups")
        QQC2.ToolTip.visible: hovered
    }
    QQC2.CheckBox {
        id: wheel
        Kirigami.FormData.label: i18n("Panel icon:")
        text: i18n("Scroll to change profile")
    }
}
