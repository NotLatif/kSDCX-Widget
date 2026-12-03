import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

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
        var parts = [row.app.appId];
        if (row.app.title) parts.push(i18n("title ~ %1", row.app.title));
        if (row.app.process) parts.push(i18n("running %1", row.app.process));
        return parts.join(" · ");
    }

    RowLayout {
        Layout.fillWidth: true
        Kirigami.Icon {
            source: row.app.icon || "application-x-executable"
            fallback: "application-x-executable"
            Layout.preferredWidth: Kirigami.Units.iconSizes.medium
            Layout.preferredHeight: Kirigami.Units.iconSizes.medium
            opacity: row.app.enabled ? 1 : 0.4
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 0
            QQC2.Label {
                Layout.fillWidth: true
                text: row.app.active ? i18n("%1 (active)", row.app.name) : row.app.name
                font.bold: row.app.active
                elide: Text.ElideRight
            }
            QQC2.Label {
                Layout.fillWidth: true
                text: row.summary() + (row.app.hasKeymap ? "" : " · " + i18n("no keymap"))
                font: Kirigami.Theme.smallFont
                opacity: 0.7
                elide: Text.ElideRight
            }
        }
        QQC2.CheckBox {
            checked: row.app.enabled
            onToggled: row.set("enabled", checked ? 1 : 0)
            QQC2.ToolTip.text: i18n("Use this rule")
            QQC2.ToolTip.visible: hovered
            Accessible.name: i18n("Enable %1", row.app.name)
        }
        QQC2.ToolButton {
            icon.name: row.expanded ? "collapse" : "document-edit"
            text: i18n("Edit")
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

        QQC2.Label { text: i18n("Name:") }
        QQC2.TextField {
            Layout.fillWidth: true
            text: row.app.name
            onEditingFinished: if (text !== row.app.name) row.set("name", text)
        }
        QQC2.Label { text: i18n("Title contains:") }
        QQC2.TextField {
            Layout.fillWidth: true
            text: row.app.title
            placeholderText: i18n("any title (regular expression)")
            onEditingFinished: if (text !== row.app.title) row.set("title", text)
            QQC2.ToolTip.text: i18n("Last seen title: %1", row.app.seenTitle || "–")
            QQC2.ToolTip.visible: hovered
        }
        QQC2.Label { text: i18n("Running program:") }
        RowLayout {
            Layout.fillWidth: true
            QQC2.TextField {
                id: processField
                Layout.fillWidth: true
                text: row.app.process
                placeholderText: i18n("any (e.g. claude)")
                onEditingFinished: if (text !== row.app.process) row.set("process", text)
            }
            Repeater {
                model: row.app.seenProcesses.slice(0, 3)
                QQC2.Button {
                    required property string modelData
                    text: modelData
                    flat: true
                    onClicked: row.set("process", modelData)
                    QQC2.ToolTip.text: i18n("Only match while %1 runs in this window", modelData)
                    QQC2.ToolTip.visible: hovered
                }
            }
        }
        QQC2.Label { text: i18n("Keymap:") }
        QQC2.Button {
            Layout.fillWidth: true
            enabled: row.applet.connected && !row.applet.paused && (!row.applet.activeApp || row.app.active)
            text: row.applet.activeApp ? i18n("Switch to the profile to copy from first")
                : i18n("Copy from profile %1 (current)", row.applet.connected ? row.applet.info.profile + 1 : "–")
            icon.name: "edit-copy"
            onClicked: row.applet.run("app keymap" + row.applet.appArgs(row.app))
            QQC2.ToolTip.text: i18n("Design the keys on any profile in the web configurator, switch to that profile, then copy it here.")
            QQC2.ToolTip.visible: hovered
        }
        Item { Layout.preferredWidth: 1 }
        RowLayout {
            QQC2.Button {
                icon.name: "arrow-up"
                text: i18n("Up")
                enabled: row.index > 0
                onClicked: row.applet.run("app up" + row.applet.appArgs(row.app))
                QQC2.ToolTip.text: i18n("Rules are checked from the top; the first match wins")
                QQC2.ToolTip.visible: hovered
            }
            QQC2.Button {
                icon.name: "arrow-down"
                text: i18n("Down")
                enabled: row.index < row.total - 1
                onClicked: row.applet.run("app down" + row.applet.appArgs(row.app))
            }
            Item { Layout.fillWidth: true }
            QQC2.Button {
                icon.name: "edit-delete"
                text: i18n("Delete")
                onClicked: row.applet.run("app delete" + row.applet.appArgs(row.app))
            }
        }
    }
}
