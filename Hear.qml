// What the user is saying to the voice (qh_words.py): a microphone that
// breathes while it is open, and the newest words. `hear` is {text, sure}: the
// first `sure` letters will not change any more.
import QtQuick
import QtQuick.Shapes

Item {
    id: hears
    property var hear: null
    property string family: ""
    readonly property string text: (hear || {}).text || ""
    readonly property color accent: "#ff8a75"
    height: 20

    function safe(text) { return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }

    Rectangle {
        x: -4; width: 22; height: 22; radius: 11
        anchors.verticalCenter: parent.verticalCenter
        color: hears.accent
        SequentialAnimation on opacity {
            running: hears.visible; loops: Animation.Infinite
            NumberAnimation { from: 0.08; to: 0.3; duration: 700; easing.type: Easing.InOutSine }
            NumberAnimation { from: 0.3; to: 0.08; duration: 700; easing.type: Easing.InOutSine }
        }
    }
    Shape {
        width: 14; height: 14
        anchors.verticalCenter: parent.verticalCenter
        preferredRendererType: Shape.CurveRenderer
        ShapePath { strokeWidth: -1; fillColor: hears.accent; PathSvg { path: "M7 1A2.1 2.1 0 0 1 9.1 3.1V6.2A2.1 2.1 0 0 1 4.9 6.2V3.1A2.1 2.1 0 0 1 7 1Z" } }
        ShapePath { strokeColor: hears.accent; strokeWidth: 1.2; fillColor: "transparent"; capStyle: ShapePath.RoundCap; PathSvg { path: "M2.8 6.4A4.2 4.2 0 0 0 11.2 6.4M7 10.6V12.8" } }
    }
    Text {   // on one line: when it gets long, its beginning goes
        x: 24; width: parent.width - 24
        anchors.verticalCenter: parent.verticalCenter
        readonly property int sure: (hears.hear || {}).sure || 0
        textFormat: Text.StyledText
        text: hears.text === "" ? "Listening…" : hears.safe(hears.text.slice(0, sure)) + "<font color=\"#8b9094\">" + hears.safe(hears.text.slice(sure)) + "</font>"
        color: hears.text === "" ? "#8b9094" : "#f6f7f7"
        elide: Text.ElideLeft; maximumLineCount: 1
        font { family: hears.family; pixelSize: 15; letterSpacing: 0.1 }
    }
}
