import QtQuick
import QtQuick.Controls as QQC2
import org.kde.kirigami as Kirigami

// Clickable colour square.
QQC2.AbstractButton {
    id: swatch
    property color color: "transparent"
    property string label: ""
    property real size: Kirigami.Units.gridUnit * 1.6
    signal activated()
    implicitWidth: size
    implicitHeight: size
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    onClicked: activated()
    Accessible.name: label
    QQC2.ToolTip.text: label + " · " + String(swatch.color)
    QQC2.ToolTip.visible: hovered
    contentItem: Item {}
    background: Rectangle {
        radius: Kirigami.Units.cornerRadius
        color: swatch.color
        opacity: swatch.enabled ? 1 : 0.4
        border.width: swatch.hovered || swatch.visualFocus ? 2 : 1
        border.color: swatch.hovered || swatch.visualFocus ? Kirigami.Theme.highlightColor
            : Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.35)
    }
}
