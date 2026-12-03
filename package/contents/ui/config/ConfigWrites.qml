import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasma5support as Plasma5Support

// Read-only counter of writes the service has sent to the keypad, for keeping an
// eye on chip wear. Refreshed while the page is open.
Kirigami.FormLayout {
    id: page
    property var writes: null
    property string since: ""
    property string error: ""

    function codePath() {
        return decodeURIComponent(Qt.resolvedUrl("../../code/sdcx_keypad.py").toString().replace(/^file:\/\//, ""));
    }
    readonly property string statusCommand: "python3 -I '" + codePath().replace(/'/g, "'\\''") + "' --json status"

    Plasma5Support.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        onNewData: function(sourceName, data) {
            disconnectSource(sourceName);
            try {
                var status = JSON.parse(data.stdout);
                if (!status.service || !status.writes) throw new Error("no service");
                page.writes = status.writes;
                page.since = status.writesSince || "";
                page.error = "";
            } catch (e) {
                page.error = i18n("The keypad service isn't running, so the counts can't be read.");
            }
        }
    }
    Timer {
        interval: 2000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: executable.connectSource(page.statusCommand)
    }

    Kirigami.InlineMessage {
        Layout.fillWidth: true
        visible: page.error !== ""
        type: Kirigami.MessageType.Warning
        text: page.error
    }
    QQC2.Label {
        Kirigami.FormData.label: i18n("Counting since:")
        text: page.since || "–"
    }
    QQC2.Label {
        Kirigami.FormData.label: i18n("Single-key writes:")
        text: page.writes ? (page.writes.key || 0) : "–"
    }
    QQC2.Label {
        Kirigami.FormData.label: i18n("Keymap writes:")
        text: page.writes ? page.writes.keymap : "–"
    }
    QQC2.Label {
        Kirigami.FormData.label: i18n("Lighting writes:")
        text: page.writes ? page.writes.light : "–"
    }
    QQC2.Label {
        Kirigami.FormData.label: i18n("Key colour writes:")
        text: page.writes ? page.writes.rgb : "–"
    }
    QQC2.Label {
        Kirigami.FormData.label: i18n("Profile switches:")
        text: page.writes ? page.writes.profile : "–"
    }
    QQC2.Label {
        Layout.maximumWidth: Kirigami.Units.gridUnit * 24
        wrapMode: Text.WordWrap
        opacity: 0.7
        text: i18n("Writes this widget's service sent to the keypad. The pad's own profile key and other programs aren't counted. Whether each write reaches the pad's flash memory is unknown.")
    }
}
