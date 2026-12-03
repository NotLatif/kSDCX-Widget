import QtQuick
import org.kde.plasma.configuration

ConfigModel {
    ConfigCategory {
        name: i18n("General")
        icon: "preferences-system"
        source: "config/ConfigGeneral.qml"
    }
    ConfigCategory {
        name: i18n("Profile Shortcuts")
        icon: "preferences-desktop-keyboard-shortcut"
        source: "config/ConfigShortcuts.qml"
    }
    ConfigCategory {
        name: i18n("Write Counter")
        icon: "view-statistics"
        source: "config/ConfigWrites.qml"
    }
}
