// What the user sees while the AI drives: the step it is on, how to stop it,
// and one thin line that fills up with the plan. `view` is the JSON the
// server writes (see Popup in qwen_hands.py):
//   steps: [[verb, words], ...]   at: the step it is on   ahead: a real plan
//   phase: seek | lock | done | fail   note: why it failed   took: seconds
//   total: [steps, seconds] of the whole task
import QtQuick
import QtQuick.Shapes

Item {
    id: banner
    property string mode: "acting"   // acting | waiting | stopped | done | idle
    property string why: ""
    property bool away: false        // it fades out, with the words it has
    property var view: ({})
    readonly property var steps: view.steps || []
    readonly property int at: view.at || 0
    readonly property string phase: view.phase || "seek"
    readonly property bool ahead: view.ahead === true
    readonly property bool stopped: mode === "stopped"
    readonly property bool failed: phase === "fail" && !stopped && mode !== "waiting"
    readonly property bool complete: mode === "done" && !failed
    readonly property color accent: stopped ? "#c9cdd0" : failed ? "#f0b35a" : "#3ddc84"
    readonly property var words: {   // [quiet, clear]
        if (stopped) return ["", "Stopped. The mouse is yours."];
        if (mode === "waiting") return ["", "Thinking"];
        if (failed) return ["Stuck", view.note || "it is not on the screen"];
        if (mode === "done" || mode === "idle") return [mode === "done" ? "Done" : "Idle", sum(view.total || [0, 0])];
        if (phase === "done") return ["Done", sum([steps.length, view.took || 0])];
        const s = steps[at];
        return s ? [s[0].charAt(0).toUpperCase() + s[0].slice(1), s[1]] : ["", "AI is using your mouse"];
    }
    width: 500; height: 60
    FontLoader { id: face; source: "font/Outfit-Regular.ttf" }   // licence: font/OFL.txt
    FontLoader { source: "font/Outfit-Light.ttf" }

    function sum(total) {
        const s = Math.round(total[1]);
        return total[0] + (total[0] === 1 ? " step in " : " steps in ") + (s < 60 ? total[1].toFixed(1) + " s" : Math.floor(s / 60) + " min " + s % 60 + " s");
    }
    function say() {
        const next = one.front ? two : one, last = one.front ? one : two;
        if (last.quiet === words[0] && last.clear === words[1]) return;
        next.quiet = words[0]; next.clear = words[1];
        next.front = true; last.front = false;
        come.target = next; go.target = last;
        rise.target = next; leave.target = last;
        swap.restart();
    }
    onWordsChanged: say()
    Component.onCompleted: { say(); shell.open = true; }

    Repeater {   // a soft shadow
        model: 5
        Rectangle {
            required property int index
            anchors.horizontalCenter: shell.horizontalCenter
            y: shell.y + 4 - 2 * index
            width: shell.width + 4 * index - 4; height: shell.height + 4 * index - 4
            radius: height / 2; color: "#0d000000"; opacity: shell.opacity
        }
    }
    Rectangle {
        id: shell
        property bool open: false
        readonly property bool up: open && !banner.away
        anchors.horizontalCenter: parent.horizontalCenter
        width: 466; height: 40; radius: 20
        y: up ? 6 : 1
        opacity: up ? 1 : 0
        color: "#0d0f10"
        border { width: 1; color: "#1fffffff" }
        Behavior on y { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
        Behavior on opacity { NumberAnimation { duration: 180 } }

        Shape {   // the AI's pointer: bright once it has found its target
            id: arrow
            property real calm: 1
            x: 20; width: 14; height: 14
            anchors.verticalCenter: parent.verticalCenter
            preferredRendererType: Shape.CurveRenderer
            opacity: banner.mode === "waiting" ? calm : banner.phase === "seek" && !banner.stopped && !banner.complete && banner.steps.length ? 0.55 : 1
            Behavior on opacity { enabled: banner.mode !== "waiting"; NumberAnimation { duration: 120 } }
            SequentialAnimation {
                running: banner.mode === "waiting"; loops: Animation.Infinite
                NumberAnimation { target: arrow; property: "calm"; to: 0.3; duration: 800; easing.type: Easing.InOutSine }
                NumberAnimation { target: arrow; property: "calm"; to: 1; duration: 800; easing.type: Easing.InOutSine }
            }
            ShapePath {
                strokeWidth: -1; fillColor: banner.accent
                PathSvg { path: "M1.5 0.8L12.6 6.1L7.8 7.7L5.9 12.4Z" }
            }
        }

        component Words: Row {
            property bool front: false
            property string quiet: ""
            property string clear: ""
            x: 44; spacing: 7
            height: shell.height
            opacity: 0
            Text {
                id: verb
                visible: text !== ""
                text: parent.quiet; textFormat: Text.PlainText
                color: "#8b9094"
                font { family: face.name; pixelSize: 15; weight: Font.Light }
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {   // it comes from the AI: never as markup
                text: parent.clear; textFormat: Text.PlainText
                color: "#f6f7f7"; elide: Text.ElideRight
                width: Math.min(implicitWidth, hint.x - 58 - (verb.visible ? verb.width + 7 : 0))
                font { family: face.name; pixelSize: 15; letterSpacing: 0.1 }
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        Words { id: one }
        Words { id: two; front: true }
        ParallelAnimation {
            id: swap
            NumberAnimation { id: come; property: "opacity"; from: 0; to: 1; duration: 200; easing.type: Easing.OutCubic }
            NumberAnimation { id: rise; property: "y"; from: 6; to: 0; duration: 240; easing.type: Easing.OutCubic }
            NumberAnimation { id: go; property: "opacity"; to: 0; duration: 110 }
            NumberAnimation { id: leave; property: "y"; to: -5; duration: 110 }
        }

        Text {
            id: hint
            anchors { right: parent.right; rightMargin: 20; verticalCenter: parent.verticalCenter }
            text: banner.stopped ? banner.why : banner.mode === "done" ? "the mouse is yours" : banner.mode === "idle" ? "it may go on" : "Esc twice to stop"
            textFormat: Text.PlainText
            color: "#8b9094"
            font { family: face.name; pixelSize: 11; letterSpacing: 0.1 }
        }

        Rectangle {   // how far the plan is
            x: 20; anchors.bottom: parent.bottom
            height: 1.5; radius: 0.75; color: banner.accent
            opacity: banner.ahead || banner.complete ? 1 : 0
            width: (shell.width - 40) * (banner.phase === "done" || banner.complete ? 1 : (banner.at + (banner.phase === "lock" ? 1 : 0)) / Math.max(1, banner.steps.length))
            Behavior on width { NumberAnimation { duration: 320; easing.type: Easing.OutCubic } }
            Behavior on opacity { NumberAnimation { duration: 200 } }
        }
    }
}
