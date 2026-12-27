// What the user sees while the AI drives: the step it is on, how to stop it,
// what it says, and one thin line that fills up with the plan. `view` is the
// JSON the server writes (see Popup in qwen_hands.py):
//   steps: [[verb, words], ...]   at: the step it is on   ahead: a real plan
//   phase: seek | lock | done | fail   note: why it failed   took: seconds
//   total: [steps, seconds] of the whole task
//   say: {n, text, keep}: words of the AI, for as long as they take to read
//   hear: {text, sure}: the microphone is open, and what was heard so far
import QtQuick
import QtQuick.Shapes

Item {
    id: banner
    // acting | waiting | stopped | done | idle | paused | going | offer
    property string mode: "acting"
    property string why: ""
    property bool away: false        // it fades out, with the words it has
    property var view: ({})
    property real knob: 0            // room for a button at the right end
    property real card: 0            // so tall is the card that covers it
    readonly property var steps: view.steps || []
    readonly property int at: view.at || 0
    readonly property string phase: view.phase || "seek"
    readonly property bool ahead: view.ahead === true
    readonly property bool stopped: mode === "stopped"
    readonly property bool resting: mode === "paused" || mode === "offer"   // the user has the mouse
    readonly property bool failed: phase === "fail" && !stopped && !resting && mode !== "going" && mode !== "waiting"
    readonly property bool complete: mode === "done" && !failed
    readonly property bool hearing: !!view.hear
    readonly property color accent: stopped || resting ? "#c9cdd0" : failed ? "#f0b35a" : "#3ddc84"
    property string said: ""
    readonly property string say: stopped || resting || mode === "going" ? "" : said
    onViewChanged: {
        const s = view.say;
        if (!s || s.n === read.n) return;
        read.n = s.n; said = s.text;
        read.interval = Math.max(2400, 1200 + 50 * s.text.length);
        if (s.keep) read.stop(); else read.restart();
    }
    Timer { id: read; property int n: 0; onTriggered: banner.said = "" }
    readonly property var words: {   // [quiet, clear]
        if (stopped) return ["", "Stopped. The mouse is yours."];
        if (mode === "paused") return ["Paused", "the mouse is yours"];
        if (mode === "going") return ["", "Going on…"];
        if (mode === "offer") return ["Paused", why];
        if (say !== "") return ["", say];
        if (mode === "waiting") return ["", "Thinking"];
        if (failed) return ["Stuck", view.note || "it is not on the screen"];
        if (mode === "done" || mode === "idle") return [mode === "done" ? "Done" : "Idle", sum(view.total || [0, 0])];
        if (phase === "done") return ["Done", sum([steps.length, view.took || 0])];
        const s = steps[at];
        return s ? [s[0].charAt(0).toUpperCase() + s[0].slice(1), s[1]] : ["", "AI is using your mouse"];
    }
    readonly property string how: {   // what the user can do
        if (hearing) return view.hear.text ? "" : "Esc calls it off";
        if (stopped) return why;
        if (say !== "") return view.reply === true ? "Ctrl twice to reply" : "";
        if (mode === "paused") return "goes on when you rest";
        if (mode === "going") return "move the mouse to keep it";
        if (mode === "offer") return "Ctrl twice or";
        if (mode === "waiting" && why === "yours") return "the mouse is yours";
        if (mode === "done") return "the mouse is yours";
        if (mode === "idle") return "it may go on";
        return mode === "waiting" ? "Ctrl twice to talk  ·  Esc twice to stop" : "Esc twice to stop";
    }
    width: 500; height: 60
    FontLoader { id: face; source: "font/Outfit-Regular.ttf" }   // licence: font/OFL.txt
    FontLoader { source: "font/Outfit-Light.ttf" }

    function sum(total) {
        const s = Math.round(total[1]);
        return total[0] + (total[0] === 1 ? " step in " : " steps in ") + (s < 60 ? total[1].toFixed(1) + " s" : Math.floor(s / 60) + " min " + s % 60 + " s");
    }
    function put() {
        const next = one.front ? two_ : one, last = one.front ? one : two_;
        if (last.quiet === words[0] && last.clear === words[1]) return;
        next.quiet = words[0]; next.clear = words[1]; next.said = say !== "";
        next.front = true; last.front = false;
        come.target = next; go.target = last;
        rise.target = next; leave.target = last;
        swap.restart();
    }
    onWordsChanged: put()
    Component.onCompleted: { put(); shell.open = true; }

    Repeater {   // a soft shadow, also around the card
        model: 5
        Rectangle {
            required property int index
            readonly property real tall: banner.card || shell.height
            anchors.horizontalCenter: shell.horizontalCenter
            y: (banner.card ? 6 : shell.y) + 4 - 2 * index
            width: shell.width + 4 * index - 4; height: tall + 4 * index - 4
            radius: 20 + 2 * index - 2; color: "transparent"
            border { width: 2 * index + 8; color: "#0d000000" }
            opacity: shell.up ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 180 } }
        }
    }
    Rectangle {
        id: shell
        property bool open: false
        readonly property bool up: open && !banner.away
        readonly property bool two: !banner.hearing && (one.front ? one : two_).tall
        anchors.horizontalCenter: parent.horizontalCenter
        width: 466; height: two ? 54 : 40; radius: 20
        y: up ? two ? 3 : 6 : 1
        opacity: up ? 1 : 0
        visible: !banner.card
        color: "#0d0f10"
        border { width: 1; color: "#1fffffff" }
        Behavior on y { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
        Behavior on height { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
        Behavior on opacity { NumberAnimation { duration: 180 } }

        Shape {   // the AI's pointer: bright once it has found its target
            id: arrow
            property real calm: 1
            x: 20; width: 14; height: 14
            anchors.verticalCenter: parent.verticalCenter
            preferredRendererType: Shape.CurveRenderer
            visible: !banner.hearing
            opacity: banner.resting ? 0 : banner.mode === "waiting" ? calm : banner.phase === "seek" && !banner.stopped && !banner.complete && banner.steps.length ? 0.55 : 1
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
        Row {   // two bars: it rests
            x: 21.5; spacing: 4
            anchors.verticalCenter: parent.verticalCenter
            visible: !banner.hearing
            opacity: banner.resting ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 120 } }
            Repeater { model: 2; Rectangle { width: 3; height: 11; radius: 1.5; color: banner.accent } }
        }

        component Words: Row {
            property bool front: false
            property bool said: false      // the AI's own words may take two lines
            property string quiet: ""
            property string clear: ""
            readonly property bool tall: said && words_.lineCount > 1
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
                id: words_
                text: parent.clear; textFormat: Text.PlainText
                color: "#f6f7f7"; elide: Text.ElideRight
                wrapMode: parent.said ? Text.Wrap : Text.NoWrap
                maximumLineCount: parent.said ? 2 : 1
                lineHeight: 1.05
                width: Math.min(implicitWidth, (parent.said && hint.text === "" ? shell.width - 22 : hint.x) - 58 - (verb.visible ? verb.width + 7 : 0))
                font { family: face.name; pixelSize: parent.said ? 14.5 : 15; letterSpacing: 0.1 }
                anchors.verticalCenter: parent.verticalCenter
            }
        }
        Item {
            visible: !banner.hearing
            Words { id: one }
            Words { id: two_; front: true }
        }
        Hear {   // while the user speaks: only that
            x: 20; width: hint.x - 20 - (hint.text === "" ? 0 : 14)
            anchors.verticalCenter: parent.verticalCenter
            visible: banner.hearing
            hear: banner.view.hear || null; family: face.name
        }
        ParallelAnimation {
            id: swap
            NumberAnimation { id: come; property: "opacity"; from: 0; to: 1; duration: 200; easing.type: Easing.OutCubic }
            NumberAnimation { id: rise; property: "y"; from: 6; to: 0; duration: 240; easing.type: Easing.OutCubic }
            NumberAnimation { id: go; property: "opacity"; to: 0; duration: 110 }
            NumberAnimation { id: leave; property: "y"; to: -5; duration: 110 }
        }

        Text {
            id: hint
            anchors { right: parent.right; rightMargin: 20 + banner.knob; verticalCenter: parent.verticalCenter }
            text: banner.how
            textFormat: Text.PlainText
            color: "#8b9094"
            font { family: face.name; pixelSize: 11; letterSpacing: 0.1 }
        }

        Rectangle {   // how far the plan is; while it is going on: how soon
            id: line
            x: 20; anchors.bottom: parent.bottom
            height: 1.5; radius: 0.75; color: banner.accent
            visible: !banner.hearing
            opacity: banner.mode === "going" || !banner.resting && !banner.stopped && (banner.ahead || banner.complete) ? 1 : 0
            width: (shell.width - 40) * (banner.mode === "going" ? soon : banner.phase === "done" || banner.complete ? 1 : (banner.at + (banner.phase === "lock" ? 1 : 0)) / Math.max(1, banner.steps.length))
            property real soon: 0
            NumberAnimation on soon { running: banner.mode === "going"; from: 0; to: 1; duration: 560 }
            Behavior on width { enabled: banner.mode !== "going"; NumberAnimation { duration: 320; easing.type: Easing.OutCubic } }
            Behavior on opacity { NumberAnimation { duration: 200 } }
        }
    }
}
