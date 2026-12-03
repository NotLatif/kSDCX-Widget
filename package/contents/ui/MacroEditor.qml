import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kquickcontrols as KQuickControls

ColumnLayout {
    id: root
    property int slot: 0
    property bool recording: false
    readonly property var actions: editor.macros[slot] || []
    function stop() {
        if (recording) {
            recording = false;
            editor.stopRecording(slot);
        }
    }
    onVisibleChanged: if (!visible) stop()
    Connections {
        target: editor
        function onMacrosChanged() { if (!editor.macros.length) root.stop(); }
    }
    QQC2.Label {
        text: qsTr("Macros are shared by every profile. Apply writes the entire shared area.")
        Layout.fillWidth: true
        wrapMode: Text.WordWrap
    }
    RowLayout {
        QQC2.Label { text: qsTr("%1 / 1008 actions").arg(editor.macroUsed) + (editor.macroDirty ? qsTr(" · Unapplied changes") : "") }
        QQC2.Button {
            text: qsTr("Apply to pad")
            enabled: editor.macroDirty && !editor.busy && !root.recording
            onClicked: editor.applyMacros()
        }
        QQC2.Button {
            text: editor.macros.length ? qsTr("Revert / Read pad") : qsTr("Read pad")
            enabled: !editor.busy && !root.recording
            onClicked: editor.readMacros()
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.fillHeight: true
        QQC2.ScrollView {
            Layout.preferredWidth: 250
            Layout.fillHeight: true
            contentWidth: availableWidth
            ColumnLayout {
                width: parent.width
                Repeater {
                    model: 16
                    QQC2.Button {
                        required property int index
                        Layout.fillWidth: true
                        text: "M" + index + " · " + (editor.macroNames[index] || "") + " (" + ((editor.macros[index] || []).length) + ")"
                        highlighted: root.slot === index
                        enabled: !root.recording
                        onClicked: root.slot = index
                    }
                }
            }
        }
        Kirigami.Separator { Layout.fillHeight: true }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            enabled: editor.macros.length > 0 && !editor.busy
            QQC2.TextField {
                Layout.fillWidth: true
                enabled: !root.recording
                text: editor.macroNames[root.slot] || ""
                placeholderText: qsTr("Macro name")
                maximumLength: 100
                Accessible.name: qsTr("Macro name")
                onTextEdited: editor.renameMacro(root.slot, text)
            }
            QQC2.ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: parent.width
                    Repeater {
                        model: root.actions
                        RowLayout {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            enabled: !root.recording
                            QQC2.Label { text: editor.actionLabel(modelData); Layout.fillWidth: true; elide: Text.ElideRight }
                            QQC2.Label { text: qsTr("Delay (ms)") }
                            QQC2.SpinBox { from: 0; to: 65535; editable: true; value: modelData.delay; onValueModified: editor.macroDelay(root.slot, index, value) }
                            QQC2.Button { text: "↑"; Accessible.name: qsTr("Move up"); enabled: index > 0; onClicked: editor.moveAction(root.slot, index, -1) }
                            QQC2.Button { text: "↓"; Accessible.name: qsTr("Move down"); enabled: index + 1 < root.actions.length; onClicked: editor.moveAction(root.slot, index, 1) }
                            QQC2.Button { icon.name: "edit-delete"; Accessible.name: qsTr("Remove action"); onClicked: editor.removeAction(root.slot, index) }
                        }
                    }
                }
            }
            RowLayout {
                enabled: !root.recording
                KQuickControls.KeySequenceItem {
                    id: tap
                    modifierlessAllowed: true
                    multiKeyShortcutsAllowed: false
                    checkForConflictsAgainst: KQuickControls.ShortcutType.None
                }
                QQC2.Button { text: qsTr("Add key tap"); onClicked: editor.addTap(root.slot, tap.keySequence) }
            }
            RowLayout {
                enabled: !root.recording
                QQC2.ComboBox { id: key; model: editor.choices.keys; Layout.fillWidth: true }
                QQC2.ComboBox { id: keyDown; model: [qsTr("Press"), qsTr("Release")] }
                QQC2.Button { text: qsTr("Add key"); onClicked: editor.addAction(root.slot, 2, editor.choices.usages[key.currentIndex], keyDown.currentIndex === 0) }
            }
            RowLayout {
                enabled: !root.recording
                QQC2.ComboBox { id: mouse; model: [qsTr("Left"), qsTr("Right"), qsTr("Middle"), qsTr("Forward"), qsTr("Back")] }
                QQC2.ComboBox { id: mouseDown; model: [qsTr("Press"), qsTr("Release")] }
                QQC2.Button { text: qsTr("Add mouse button"); onClicked: editor.addAction(root.slot, 3, [1, 2, 4, 8, 16][mouse.currentIndex], mouseDown.currentIndex === 0) }
                QQC2.ComboBox { id: wheel; model: [qsTr("Wheel up"), qsTr("Wheel down"), qsTr("Scroll Left"), qsTr("Scroll Right")] }
                QQC2.Button { text: qsTr("Add wheel"); onClicked: editor.addAction(root.slot, wheel.currentIndex < 2 ? 4 : 5, [1, 255, 255, 1][wheel.currentIndex], false) }
            }
            RowLayout {
                QQC2.CheckBox { id: fixed; text: qsTr("Fixed delay"); enabled: !root.recording }
                QQC2.SpinBox { id: delay; from: 0; to: 65535; value: 50; editable: true; enabled: fixed.checked && !root.recording }
                QQC2.Button {
                    text: root.recording ? qsTr("Stop recording") : qsTr("Record")
                    onClicked: {
                        if (root.recording) root.stop();
                        else { editor.startRecording(); root.recording = true; recorder.forceActiveFocus(); }
                    }
                }
            }
            QQC2.Frame {
                Layout.fillWidth: true
                visible: root.recording
                contentItem: QQC2.Label { text: qsTr("Recording while this area has focus. Click Stop to finish. Desktop shortcuts may be intercepted."); wrapMode: Text.WordWrap }
                Item {
                    id: recorder
                    anchors.fill: parent
                    focus: root.recording
                    onActiveFocusChanged: if (!activeFocus) root.stop()
                    Keys.onPressed: function(event) {
                        event.accepted = true;
                        if (!event.isAutoRepeat) editor.recordKey(root.slot, event.key, event.nativeScanCode, true, fixed.checked ? delay.value : -1);
                    }
                    Keys.onReleased: function(event) {
                        event.accepted = true;
                        if (!event.isAutoRepeat) editor.recordKey(root.slot, event.key, event.nativeScanCode, false, fixed.checked ? delay.value : -1);
                    }
                }
            }
        }
    }
}
