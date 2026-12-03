import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kquickcontrols

// Global shortcuts that switch profile instantly (no polling). They are normal
// KDE command shortcuts ("Keypad: next/previous profile"), so they also appear
// in System Settings → Shortcuts. Map a keypad key to the same combo in the web
// configurator, in every profile you use.
Kirigami.FormLayout {
    property string cfg_nextShortcut
    property string cfg_prevShortcut

    KeySequenceItem {
        id: next
        Kirigami.FormData.label: i18n("Next profile:")
        keySequence: cfg_nextShortcut
        patterns: ShortcutPattern.Modifier | ShortcutPattern.ModifierAndKey
        onKeySequenceModified: cfg_nextShortcut = keySequence
    }
    KeySequenceItem {
        id: prev
        Kirigami.FormData.label: i18n("Previous profile:")
        keySequence: cfg_prevShortcut
        patterns: ShortcutPattern.Modifier | ShortcutPattern.ModifierAndKey
        onKeySequenceModified: cfg_prevShortcut = keySequence
    }
    QQC2.Label {
        Layout.maximumWidth: Kirigami.Units.gridUnit * 24
        wrapMode: Text.WordWrap
        opacity: 0.7
        text: i18n("These switch profile and apply its lighting instantly, skipping unticked profiles. To use a key on the pad, map it to the same combination in the web configurator, in every profile you use (key mappings are stored per profile).")
    }
}
