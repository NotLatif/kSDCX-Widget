import QtQuick
import org.kde.kirigami as Kirigami

// Rounded square showing the active profile number. The ring takes the
// profile's saved lighting colour when it has one.
Item {
    id: badge
    property string text: "–"
    property string accent: ""
    property bool dim: false
    property bool paused: false
    property string iconSource: ""      // app icon replaces the number while an app rule is active

    Rectangle {
        anchors.fill: parent
        radius: width * 0.28
        color: Qt.rgba(Kirigami.Theme.highlightColor.r, Kirigami.Theme.highlightColor.g,
                       Kirigami.Theme.highlightColor.b, badge.dim ? 0.08 : 0.18)
        border.width: Math.max(1, Math.round(width / 14))
        border.color: badge.dim ? Kirigami.Theme.disabledTextColor
            : (badge.accent !== "" ? badge.accent : Kirigami.Theme.highlightColor)
    }
    Kirigami.Icon {
        visible: badge.iconSource !== ""
        source: badge.iconSource
        anchors.centerIn: parent
        width: Math.round(badge.width * 0.66)
        height: width
        fallback: "application-x-executable"
    }
    Text {
        visible: badge.iconSource === ""
        anchors.centerIn: parent
        text: badge.text
        color: badge.dim ? Kirigami.Theme.disabledTextColor : Kirigami.Theme.textColor
        font.bold: true
        font.pixelSize: Math.round(badge.height * (badge.text.length > 1 ? 0.48 : 0.62))
    }
    Kirigami.Icon {
        visible: badge.paused
        source: "media-playback-pause"
        width: Math.round(badge.width * 0.42)
        height: width
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: -Math.round(width * 0.15)
    }
}
