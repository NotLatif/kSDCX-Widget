import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.iconthemes as KIconThemes

// One window rule: summary line, and an editor for its match conditions and keymap.
ColumnLayout {
    id: row
    required property var applet
    required property var app
    required property int index
    required property int total
    property bool expanded: false
    spacing: Kirigami.Units.smallSpacing

    function set(field, value) {
        row.applet.run("app set" + row.applet.appArgs(row.app) + " --" + field + " " + row.applet.shellQuote(value));
    }
    function summary() {
        if (row.app.default) return qsTr("Fallback when no app matches");
        var parts = [row.app.appId];
        if (row.app.title) parts.push(qsTr("title ~ %1").arg(row.app.title));
        if (row.app.process) parts.push(qsTr("running %1").arg(row.app.process));
        return parts.join(" · ");
    }

    // KDE's icon picker: theme icons, or "Browse…" for any image file.
    KIconThemes.IconDialog {
        id: iconDialog
        title: qsTr("Choose an icon for %1").arg(row.app.name)
        user: true
        onAccepted: if (iconName && iconName !== row.app.icon) row.set("icon", iconName)
    }

    RowLayout {
        Layout.fillWidth: true
        QQC2.ToolButton {
            icon.name: row.app.icon && row.app.icon.indexOf("/") === 0 ? "" : (row.app.icon || "application-x-executable")
            icon.source: row.app.icon && row.app.icon.indexOf("/") === 0 ? "file://" + row.app.icon : ""
            icon.width: Kirigami.Units.iconSizes.medium
            icon.height: Kirigami.Units.iconSizes.medium
            display: QQC2.AbstractButton.IconOnly
            text: qsTr("Change icon")
            opacity: row.app.enabled ? 1 : 0.4
            onClicked: iconDialog.open()
            QQC2.ToolTip.text: qsTr("Change icon…")
            QQC2.ToolTip.visible: hovered
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 0
            QQC2.Label {
                Layout.fillWidth: true
                text: row.app.active ? qsTr("%1 (active)").arg(row.app.name) : row.app.name
                font.bold: row.app.active
                elide: Text.ElideRight
            }
            QQC2.Label {
                Layout.fillWidth: true
                text: row.summary() + (row.app.hasKeymap ? "" : " · " + qsTr("no keymap"))
                font: Kirigami.Theme.smallFont
                opacity: 0.7
                elide: Text.ElideRight
            }
        }
        QQC2.Button {
            text: qsTr("Edit…")
            onClicked: row.applet.editKeys(row.app)
        }
        QQC2.CheckBox {
            checked: row.app.enabled
            onToggled: row.set("enabled", checked ? 1 : 0)
            QQC2.ToolTip.text: qsTr("Use this rule")
            QQC2.ToolTip.visible: hovered
            Accessible.name: qsTr("Enable %1").arg(row.app.name)
        }
        QQC2.ToolButton {
            icon.name: row.expanded ? "collapse" : "document-edit"
            text: row.expanded ? qsTr("Close rule settings") : qsTr("Rule settings: name, icon, matching")
            display: QQC2.AbstractButton.IconOnly
            onClicked: row.expanded = !row.expanded
            QQC2.ToolTip.text: text
            QQC2.ToolTip.visible: hovered
        }
    }

    GridLayout {
        visible: row.expanded
        Layout.fillWidth: true
        Layout.leftMargin: Kirigami.Units.iconSizes.medium + Kirigami.Units.smallSpacing
        columns: 2
        columnSpacing: Kirigami.Units.smallSpacing
        rowSpacing: Kirigami.Units.smallSpacing

        QQC2.Label { text: qsTr("Name:") }
        QQC2.TextField {
            Layout.fillWidth: true
            text: row.app.name
            onEditingFinished: if (text !== row.app.name) row.set("name", text)
        }
        QQC2.Label { text: qsTr("Icon:") }
        RowLayout {
            Layout.fillWidth: true
            QQC2.Button {
                icon.name: row.app.icon && row.app.icon.indexOf("/") === 0 ? "" : (row.app.icon || "application-x-executable")
                icon.source: row.app.icon && row.app.icon.indexOf("/") === 0 ? "file://" + row.app.icon : ""
                text: qsTr("Choose…")
                onClicked: iconDialog.open()
            }
            QQC2.Button {
                icon.name: "edit-undo"
                text: qsTr("Reset")
                onClicked: row.set("icon", "")
                QQC2.ToolTip.text: qsTr("Use the app's own icon again")
                QQC2.ToolTip.visible: hovered
            }
        }
        QQC2.Label { text: qsTr("Title contains:"); visible: !row.app.default }
        QQC2.TextField {
            Layout.fillWidth: true
            visible: !row.app.default
            text: row.app.title
            placeholderText: qsTr("any title (regular expression)")
            onEditingFinished: if (text !== row.app.title) row.set("title", text)
            QQC2.ToolTip.text: qsTr("Last seen title: %1").arg(row.app.seenTitle || "–")
            QQC2.ToolTip.visible: hovered
        }
        QQC2.Label { text: qsTr("Running program:"); visible: !row.app.default }
        ColumnLayout {
            visible: !row.app.default
            Layout.fillWidth: true
            QQC2.TextField {
                Layout.fillWidth: true
                text: row.app.process
                placeholderText: qsTr("any (e.g. claude)")
                onEditingFinished: if (text !== row.app.process) row.set("process", text)
            }
            Flow {
                Layout.fillWidth: true
                Layout.preferredHeight: childrenRect.height
                spacing: Kirigami.Units.smallSpacing
                Repeater {
                    model: row.app.seenProcesses.slice(0, 3)
                    QQC2.Button {
                        required property string modelData
                        text: modelData
                        flat: true
                        onClicked: row.set("process", modelData)
                        QQC2.ToolTip.text: qsTr("Only match while %1 runs in this window").arg(modelData)
                        QQC2.ToolTip.visible: hovered
                    }
                }
            }
        }
        RowLayout {
            Layout.columnSpan: 2
            Layout.fillWidth: true
            QQC2.Button {
                icon.name: "arrow-up"
                text: qsTr("Up")
                enabled: row.index > 0
                onClicked: row.applet.run("app up" + row.applet.appArgs(row.app))
                QQC2.ToolTip.text: qsTr("Rules are checked from the top; the first match wins")
                QQC2.ToolTip.visible: hovered
            }
            QQC2.Button {
                icon.name: "arrow-down"
                text: qsTr("Down")
                enabled: row.index < row.total - 1
                onClicked: row.applet.run("app down" + row.applet.appArgs(row.app))
            }
            Item { Layout.fillWidth: true }
            QQC2.Button {
                icon.name: "edit-delete"
                text: qsTr("Delete")
                onClicked: row.applet.run("app delete" + row.applet.appArgs(row.app))
            }
        }
    }
}
