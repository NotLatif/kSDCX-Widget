import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

// 0-4 slider that follows the keypad value except while dragged, and sends one
// change when released.
RowLayout {
    id: levelSlider
    property int level: 0
    signal committed(int value)
    QQC2.Slider {
        id: slider
        Layout.preferredWidth: Kirigami.Units.gridUnit * 9
        from: 0
        to: 4
        stepSize: 1
        snapMode: QQC2.Slider.SnapAlways
        Binding on value {
            value: levelSlider.level
            when: !slider.pressed
            restoreMode: Binding.RestoreNone
        }
        onPressedChanged: if (!pressed && Math.round(value) !== levelSlider.level) levelSlider.committed(Math.round(value))
        Keys.onReleased: function(event) { if (Math.round(value) !== levelSlider.level) levelSlider.committed(Math.round(value)); }
    }
    QQC2.Label {
        text: Math.round(slider.value)
        Layout.minimumWidth: Kirigami.Units.gridUnit
    }
}
