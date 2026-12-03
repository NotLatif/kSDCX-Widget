import QtQuick
import QtCore
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasma5support as Plasma5Support

Kirigami.FormLayout {
    id: page
    property var info: ({})
    property string error: ""
    readonly property var connectedDevices: (info.devices || []).filter(function(d) { return d.connected; })
    readonly property string command: "python3 -I '" + decodeURIComponent(Qt.resolvedUrl("../../code/sdcx_keypad.py").toString().replace(/^file:\/\//, "")).replace(/'/g, "'\\''") + "' --json "
    Plasma5Support.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        onNewData: function(sourceName, data) {
            disconnectSource(sourceName);
            try {
                page.info = JSON.parse(data.stdout);
                page.error = page.info.requestError || (!page.info.service ? page.info.error : "") || "";
            } catch (e) { page.error = i18n("Cannot read the keypad service status."); }
        }
    }
    Timer {
        interval: 2000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: executable.connectSource(page.command + "status")
    }
    Kirigami.InlineMessage {
        visible: page.error.length > 0
        text: page.error
        type: Kirigami.MessageType.Warning
    }
    QQC2.ComboBox {
        Kirigami.FormData.label: i18n("Device:")
        model: page.connectedDevices
        textRole: "name"
        currentIndex: page.connectedDevices.findIndex(function(d) { return d.active; })
        enabled: page.connectedDevices.length > 0
        displayText: currentIndex < 0 ? i18n("No device") : currentText
        onActivated: function(index) { executable.connectSource(page.command + "use " + page.connectedDevices[index].id); }
    }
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
        text: i18n("Open settings folder")
        enabled: !!(page.info.device && page.info.device.settingsFolder)
        icon.name: "folder-open"
        onClicked: Qt.openUrlExternally("file://" + page.info.device.settingsFolder)
        QQC2.ToolTip.text: page.info.device ? page.info.device.settingsFolder : ""
        QQC2.ToolTip.visible: hovered
    }
    QQC2.CheckBox {
        id: wheel
        Kirigami.FormData.label: i18n("Panel icon:")
        text: i18n("Scroll to change profile")
    }
}
