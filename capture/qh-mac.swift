// qh-mac: everything qwen-hands needs from macOS, in one small program.
//
//   qh-mac              serve: one command per stdin line, one reply each
//   qh-mac watch        print what kind of input the user makes (stop watcher)
//   qh-mac popup FILE   the "AI is using your mouse" popup (same file as bubble.qml)
//   qh-mac classify     tests: print what `watch` would say about described events
//   qh-mac ask          show the macOS permission prompts (check.py --ask)
//
// Replies: "ok", "ok W H" + RGB bytes, "changed"/"timeout", "data N" + N bytes
// of JSON, or "err MSG". Coordinates are points of the global desktop, with
// (0,0) at the top left of the main display, the one with the menu bar.
//
// Every event made here carries MAGIC in its source user data, so the watcher
// tells it from the user's. A held button or key is released when stdin
// closes, on SIGTERM/SIGINT/SIGHUP, and after HOLD_LIMIT_S without a command.
//
// QH_MAC_DRY=FILE: post nothing; append each event to FILE as JSON (tests).
import Accelerate
import Carbon
import Cocoa
import CoreMedia
import ScreenCaptureKit

let MAGIC: Int64 = 0x7177_656e           // "qwen"
let HOLD_LIMIT_S = 12.0                  // longer than qwen_hands' MAX_HOLD_MS
let LINES_PER_NOTCH: Int32 = 3
let STREAM_IDLE_S = 30.0                 // the capture stream stops after this
let dry = ProcessInfo.processInfo.environment["QH_MAC_DRY"]

func uptime() -> Double { Double(clock_gettime_nsec_np(CLOCK_UPTIME_RAW)) / 1e9 }

struct Failure: Error { let text: String; init(_ t: String) { text = t } }

let outLock = NSLock()
func write(_ head: String, _ body: UnsafeRawBufferPointer? = nil) {
    outLock.lock(); defer { outLock.unlock() }
    func all(_ p: UnsafeRawPointer, _ n: Int) {
        var done = 0
        while done < n {
            let r = Darwin.write(1, p + done, n - done)
            if r < 0 && errno == EINTR { continue }
            if r <= 0 { return }  // the server is gone: stdin closes next
            done += r
        }
    }
    let line = Array((head + "\n").utf8)
    line.withUnsafeBytes { all($0.baseAddress!, $0.count) }
    if let body, body.count > 0 { all(body.baseAddress!, body.count) }
}

func json(_ value: Any) -> Data {
    (try? JSONSerialization.data(withJSONObject: value, options: [.fragmentsAllowed])) ?? Data("null".utf8)
}

// ---- private or Swift-hidden functions, looked up by name so that a macOS
// without one of them only loses that feature ----

func symbol<T>(_ name: String, _ type: T.Type) -> T? {
    guard let p = dlsym(UnsafeMutableRawPointer(bitPattern: -2), name) else { return nil }
    return unsafeBitCast(p, to: type)
}
typealias PSN = ProcessSerialNumber
let axGetWindow = symbol("_AXUIElementGetWindow",
    (@convention(c) (AXUIElement, UnsafeMutablePointer<CGWindowID>) -> AXError).self)
let getFrontProcess = symbol("GetFrontProcess",
    (@convention(c) (UnsafeMutablePointer<PSN>) -> OSStatus).self)
let getProcessPID = symbol("GetProcessPID",
    (@convention(c) (UnsafePointer<PSN>, UnsafeMutablePointer<pid_t>) -> OSStatus).self)
let getProcessForPID = symbol("GetProcessForPID",
    (@convention(c) (pid_t, UnsafeMutablePointer<PSN>) -> OSStatus).self)
let setFrontWindow = symbol("_SLPSSetFrontProcessWithOptions",
    (@convention(c) (UnsafePointer<PSN>, UInt32, UInt32) -> CGError).self)
let skyConnection = symbol("SLSMainConnectionID", (@convention(c) () -> Int32).self)
let spacesForWindows = symbol("SLSCopySpacesForWindows",
    (@convention(c) (Int32, Int32, CFArray) -> Unmanaged<CFArray>?).self)
let responsiblePID = symbol("responsibility_get_pid_responsible_for_pid",
    (@convention(c) (pid_t) -> pid_t).self)

/// The app macOS asks about: permissions belong to the app that started us
/// (the terminal), not to python or this helper.
func responsibleApp() -> String {
    let pid = responsiblePID?(getpid()) ?? getpid()
    var buf = [CChar](repeating: 0, count: 4096)
    proc_pidpath(pid, &buf, 4096)
    let path = String(cString: buf)
    if let r = path.range(of: ".app/") {
        return (String(path[..<r.lowerBound]) as NSString).lastPathComponent
    }
    return path.isEmpty ? "this program" : path
}

func status() -> [String: Any] {
    ["accessibility": AXIsProcessTrusted() && CGPreflightPostEventAccess(),
     "input_monitoring": CGPreflightListenEventAccess(),
     "screen_recording": CGPreflightScreenCaptureAccess(),
     "secure_input": IsSecureEventInputEnabled(), "app": responsibleApp(),
     "missing_functions": [("_AXUIElementGetWindow", axGetWindow == nil),
                           ("GetFrontProcess", getFrontProcess == nil),
                           ("GetProcessPID", getProcessPID == nil),
                           ("GetProcessForPID", getProcessForPID == nil),
                           ("_SLPSSetFrontProcessWithOptions", setFrontWindow == nil),
                           ("SLSCopySpacesForWindows", spacesForWindows == nil)]
        .filter { $0.1 }.map { $0.0 }]
}

// ---- displays and windows ----

func outputs() -> [String: Any] {
    var n: UInt32 = 0
    var ids = [CGDirectDisplayID](repeating: 0, count: 16)
    CGGetActiveDisplayList(16, &ids, &n)
    var out: [String: Any] = [:]
    for id in ids.prefix(Int(n)) {
        let b = CGDisplayBounds(id)
        out["display-\(id)"] = ["name": "display-\(id)", "logical": [
            "x": Int(b.minX), "y": Int(b.minY),
            "width": Int(b.width), "height": Int(b.height)]] as [String: Any]
    }
    return out
}

func frontPID() -> pid_t? {
    var psn = PSN(), pid: pid_t = 0
    if let f = getFrontProcess, let g = getProcessPID, f(&psn) == noErr, g(&psn, &pid) == noErr {
        return pid
    }
    return NSWorkspace.shared.frontmostApplication?.processIdentifier
}

func attribute(_ el: AXUIElement, _ name: String) -> CFTypeRef? {
    var v: CFTypeRef?
    return AXUIElementCopyAttributeValue(el, name as CFString, &v) == .success ? v : nil
}

func element(_ v: CFTypeRef?) -> AXUIElement? {
    guard let v, CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
    return (v as! AXUIElement)
}

func application(_ pid: pid_t) -> AXUIElement {
    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 0.5)  // a hung app must not hang us
    return app
}

func windowID(_ el: AXUIElement) -> Int? {
    var id: CGWindowID = 0
    return axGetWindow?(el, &id) == .success && id != 0 ? Int(id) : nil
}

func windowInfo(_ options: CGWindowListOption, _ id: Int = 0) -> [[String: Any]] {
    CGWindowListCopyWindowInfo(options, CGWindowID(id)) as? [[String: Any]] ?? []
}

/// The key window's id: what accessibility says, else the front app's top window.
func focusedID(_ onscreen: [[String: Any]]) -> Int? {
    guard let pid = frontPID() else { return nil }
    if AXIsProcessTrusted(), let w = element(attribute(application(pid), kAXFocusedWindowAttribute)),
       let id = windowID(w) { return id }
    return onscreen.first { ($0["kCGWindowOwnerPID"] as? Int) == Int(pid)
        && ($0["kCGWindowLayer"] as? Int) == 0 }?["kCGWindowNumber"] as? Int
}

func describe(_ w: [String: Any], focused: Int?) -> [String: Any]? {
    guard let id = w["kCGWindowNumber"] as? Int, let pid = w["kCGWindowOwnerPID"] as? Int,
          let b = w["kCGWindowBounds"] as? [String: Any],
          let r = CGRect(dictionaryRepresentation: b as CFDictionary),
          r.width >= 2, r.height >= 2, (w["kCGWindowAlpha"] as? Double ?? 1) > 0
    else { return nil }
    let app = NSRunningApplication(processIdentifier: pid_t(pid))?.bundleIdentifier
    var out: [String: Any] = [
        "id": id, "title": w["kCGWindowName"] as? String ?? "", "pid": pid,
        "app": app ?? (w["kCGWindowOwnerName"] as? String ?? ""), "focused": id == focused,
        "x": Int(r.minX), "y": Int(r.minY), "w": Int(r.width), "h": Int(r.height)]
    if let f = spacesForWindows, let c = skyConnection,
       let s = f(c(), 7, [id] as CFArray)?.takeRetainedValue() as? [Int], let first = s.first {
        out["space"] = first
    }
    return out
}

/// Windows on the visible Spaces, front to back, then those on other Spaces.
func windows() -> [[String: Any]] {
    let all = windowInfo([.optionAll, .excludeDesktopElements])
    let shown = windowInfo([.optionOnScreenOnly, .excludeDesktopElements])
    let focused = focusedID(shown)
    let normal = { (w: [String: Any]) in
        (w["kCGWindowLayer"] as? Int) == 0 || (w["kCGWindowNumber"] as? Int) == focused }
    let ids = Set(shown.compactMap { $0["kCGWindowNumber"] as? Int })
    var out = shown.filter(normal).compactMap { describe($0, focused: focused) }
    for w in all where normal(w) && !ids.contains(w["kCGWindowNumber"] as? Int ?? 0) {
        // apps keep many hidden helper windows: only titled ones that sit on a Space
        guard !(w["kCGWindowName"] as? String ?? "").isEmpty,
              let d = describe(w, focused: focused), d["space"] != nil else { continue }
        out.append(d)
    }
    return out
}

func focusedWindow() -> Any {
    let shown = windowInfo([.optionOnScreenOnly, .excludeDesktopElements])
    guard let id = focusedID(shown),
          let w = shown.first(where: { ($0["kCGWindowNumber"] as? Int) == id }),
          let d = describe(w, focused: id) else { return NSNull() }
    return d
}

/// [ids on screen, focused id]: the cheap check open_app polls.
func windowIDs() -> Any {
    let shown = windowInfo([.optionOnScreenOnly, .excludeDesktopElements])
    let focused = focusedID(shown)
    let ids = shown.filter { ($0["kCGWindowLayer"] as? Int) == 0 }
        .compactMap { $0["kCGWindowNumber"] as? Int }
    return [ids, focused as Any? ?? NSNull()]
}

func needAccessibility() throws {
    if dry == nil && !(AXIsProcessTrusted() && CGPreflightPostEventAccess()) {
        throw Failure("macOS does not let \(responsibleApp()) control this Mac: allow it in System "
                      + "Settings > Privacy & Security > Accessibility (on macOS 27 maybe Device Control and Data Access), then restart it")
    }
}

/// Bring one window to the front, also from another Space.
func focus(_ id: Int) throws {
    try needAccessibility()
    guard let w = windowInfo(.optionIncludingWindow, id).first,
          let pid = w["kCGWindowOwnerPID"] as? Int else { throw Failure("no window \(id)") }
    if dry != nil { record(["kind": "focus", "id": id]); return }
    let app = application(pid_t(pid))
    var psn = PSN()
    if let front = setFrontWindow, getProcessForPID?(pid_t(pid), &psn) == noErr {
        _ = front(&psn, UInt32(id), 0x200)  // 0x200: as if the user did it
    } else {
        AXUIElementSetAttributeValue(app, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
    }
    let end = uptime() + 1.0  // a Space switch is animated
    var raised = false
    while uptime() < end {
        if !raised, let list = attribute(app, kAXWindowsAttribute) as? [AXUIElement],
           let el = list.first(where: { windowID($0) == id }) {
            AXUIElementSetAttributeValue(el, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
            AXUIElementSetAttributeValue(el, kAXMainAttribute as CFString, kCFBooleanTrue)
            AXUIElementPerformAction(el, kAXRaiseAction as CFString)
            raised = true
        }
        if focusedID(windowInfo([.optionOnScreenOnly, .excludeDesktopElements])) == id { return }
        usleep(10_000)
    }
}

// ---- accessibility elements ----

let ROLES = ["AXButton": "push button", "AXMenuButton": "push button",
             "AXCheckBox": "check box", "AXRadioButton": "radio button",
             "AXDisclosureTriangle": "toggle button", "AXMenuItem": "menu item",
             "AXMenuBarItem": "menu", "AXTextField": "entry", "AXTextArea": "entry",
             "AXComboBox": "combo box", "AXPopUpButton": "combo box",
             "AXSlider": "slider", "AXIncrementor": "spin button"]
let SUBROLES = ["AXTabButton": "tab", "AXSecureTextField": "password text",
                "AXSwitch": "toggle button", "AXToggle": "toggle button"]

func elements(_ limit: Int) throws -> [[String: Any]] {
    if !AXIsProcessTrusted() { try needAccessibility() }
    guard let pid = frontPID() else { throw Failure("no focused window; focus one and try again") }
    let app = application(pid)
    guard let win = element(attribute(app, kAXFocusedWindowAttribute)) else {
        throw Failure("no focused window; focus one and try again")
    }
    if dry == nil {  // Electron apps build their tree only when asked
        AXUIElementSetAttributeValue(app, "AXManualAccessibility" as CFString, kCFBooleanTrue)
    }
    let names = [kAXRoleAttribute, kAXSubroleAttribute, kAXPositionAttribute, kAXSizeAttribute,
                 kAXEnabledAttribute, kAXTitleAttribute, kAXDescriptionAttribute,
                 kAXPlaceholderValueAttribute, kAXSelectedAttribute, kAXChildrenAttribute]
    func read(_ el: AXUIElement) -> [Any]? {
        var v: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(el, names as CFArray, AXCopyMultipleAttributeOptions(),
                                                     &v) == .success else { return nil }
        return v as? [Any]
    }
    func rect(_ v: [Any]) -> CGRect? {
        var p = CGPoint.zero, s = CGSize.zero
        guard CFGetTypeID(v[2] as CFTypeRef) == AXValueGetTypeID(),
              CFGetTypeID(v[3] as CFTypeRef) == AXValueGetTypeID(),
              AXValueGetValue(v[2] as! AXValue, .cgPoint, &p),
              AXValueGetValue(v[3] as! AXValue, .cgSize, &s) else { return nil }
        return CGRect(origin: p, size: s)
    }
    let frame = read(win).flatMap(rect)
    var out: [[String: Any]] = []
    var queue: [(AXUIElement, Int, Bool)] = []   // element, depth, part of a menu
    if let bar = element(attribute(app, kAXMenuBarAttribute)) { queue.append((bar, 0, true)) }
    queue.append((win, 0, false))
    var visited = 0, next = 0
    let end = uptime() + 3.0
    while next < queue.count, visited < 1000, out.count < limit, uptime() < end {
        let (el, depth, menu) = queue[next]
        next += 1; visited += 1
        guard depth <= 32, let v = read(el) else { continue }
        let role = v[0] as? String ?? ""
        if let kind = SUBROLES[v[1] as? String ?? ""] ?? ROLES[role], (v[4] as? Bool) != false,
           let r = rect(v), r.width >= 1, r.height >= 1,
           menu || frame == nil || role.hasPrefix("AXMenu") || frame!.intersects(r) {
            let name = [v[5], v[6], v[7]].lazy.compactMap { $0 as? String }.first { !$0.isEmpty } ?? ""
            out.append(["role": kind, "name": String(name.prefix(200)), "x": Int(r.minX), "y": Int(r.minY),
                        "width": Int(r.width), "height": Int(r.height)])
        }
        // a closed menu's items are in the tree too: go only into the open one
        if role == "AXMenuBarItem" && (v[8] as? Bool) != true { continue }
        for child in v[9] as? [AXUIElement] ?? [] { queue.append((child, depth + 1, menu)) }
    }
    return out
}

// ---- keyboard layout ----

func layoutSource() -> TISInputSource { TISCopyCurrentKeyboardLayoutInputSource().takeRetainedValue() }

func layoutName() -> String {
    guard let p = TISGetInputSourceProperty(layoutSource(), kTISPropertyInputSourceID) else { return "?" }
    return Unmanaged<CFString>.fromOpaque(p).takeUnretainedValue() as String
}

let KEYPAD: Set<UInt16> = [65, 67, 69, 71, 75, 76, 78, 81, 82, 83, 84, 85, 86, 87, 88, 89, 91, 92]

/// {character: [key code, [modifier key codes]]} of a layout (default: the
/// one in use). Characters behind a dead key are left out.
func charMap(_ name: String?) throws -> [String: Any] {
    var source = layoutSource()
    if let name {
        let want = [kTISPropertyInputSourceID as String: name] as CFDictionary
        guard let l = TISCreateInputSourceList(want, true)?.takeRetainedValue() as? [TISInputSource],
              let s = l.first else { throw Failure("no layout \(name)") }
        source = s
    }
    guard let p = TISGetInputSourceProperty(source, kTISPropertyUnicodeKeyLayoutData) else {
        throw Failure("this keyboard layout has no key table")
    }
    let data = Unmanaged<CFData>.fromOpaque(p).takeUnretainedValue() as Data
    var best: [String: (UInt16, [Int])] = [:]
    data.withUnsafeBytes { raw in
        let table = raw.bindMemory(to: UCKeyboardLayout.self).baseAddress!
        for (state, mods) in [(0, []), (2, [56]), (8, [58]), (10, [56, 58])] as [(UInt32, [Int])] {
            for code in UInt16(0)..<128 where !KEYPAD.contains(code) {
                var dead: UInt32 = 0, n = 0
                var buf = [UniChar](repeating: 0, count: 8)
                guard UCKeyTranslate(table, code, UInt16(kUCKeyActionDown), state, UInt32(LMGetKbdType()),
                                     0, &dead, 8, &n, &buf) == noErr, dead == 0, n > 0 else { continue }
                let s = String(utf16CodeUnits: buf, count: n)
                guard s.unicodeScalars.count == 1, let c = s.unicodeScalars.first,
                      c.value >= 32, c.value != 127, !(0xF700...0xF8FF).contains(c.value) else { continue }
                if best[s] == nil { best[s] = (code, mods) }  // fewest modifiers come first
            }
        }
    }
    return best.mapValues { [Int($0.0), $0.1] as [Any] }
}

// ---- mouse and keyboard ----

func record(_ value: [String: Any]) {
    guard let dry, let f = fopen(dry, "a") else { return }
    let line = json(value) + Data("\n".utf8)
    line.withUnsafeBytes { _ = fwrite($0.baseAddress, 1, $0.count, f) }
    fclose(f)
}

final class Input {
    let source: CGEventSource? = {
        let s = CGEventSource(stateID: .hidSystemState)
        // by default macOS drops the user's own events for 0.25 s after a
        // synthetic one: the user must always get through
        s?.localEventsSuppressionInterval = 0
        let all: CGEventFilterMask = [.permitLocalMouseEvents, .permitLocalKeyboardEvents, .permitSystemDefinedEvents]
        s?.setLocalEventsFilterDuringSuppressionState(all, state: .eventSuppressionStateSuppressionInterval)
        s?.setLocalEventsFilterDuringSuppressionState(all, state: .eventSuppressionStateRemoteMouseDrag)
        s?.keyboardType = CGEventSourceKeyboardType(LMGetKbdType())
        return s
    }()
    var at: CGPoint?
    var buttons: Set<Int> = []
    var keys: [Int] = []
    var lastCommand = uptime()
    var allowedAt = -10.0
    // macOS 27 joins a button's down, drags and up by this number, and
    // ignores a drag whose events do not share it
    var number = Int64(Date().timeIntervalSince1970) & 0x3fff_ffff
    var clicks: Int64 = 1
    var lastDown = (time: -10.0, button: -1, at: CGPoint.zero)

    func allowed() throws {
        if uptime() - allowedAt > 2 { try needAccessibility(); allowedAt = uptime() }
    }

    func post(_ e: CGEvent?) throws {
        guard let e else { throw Failure("macOS made no event") }
        e.setIntegerValueField(.eventSourceUserData, value: MAGIC)
        if dry == nil { e.post(tap: .cghidEventTap); return }
        record(["type": Int(e.type.rawValue), "x": e.location.x, "y": e.location.y,
                "flags": Int(e.flags.rawValue), "key": Int(e.getIntegerValueField(.keyboardEventKeycode)),
                "number": Int(e.getIntegerValueField(.mouseEventNumber)),
                "clicks": Int(e.getIntegerValueField(.mouseEventClickState)),
                "dx": Int(e.getIntegerValueField(.mouseEventDeltaX)),
                "scroll": Int(e.getIntegerValueField(.scrollWheelEventDeltaAxis1)),
                "text": unicode(e), "watcher": classify(e.type, e) ?? ""])
    }

    func unicode(_ e: CGEvent) -> String {
        guard e.type == .keyDown || e.type == .keyUp else { return "" }
        var n = 0
        var buf = [UniChar](repeating: 0, count: 32)
        e.keyboardGetUnicodeString(maxStringLength: 32, actualStringLength: &n, unicodeString: &buf)
        return String(utf16CodeUnits: buf, count: n)
    }

    static let kinds: [(CGMouseButton, CGEventType, CGEventType, CGEventType)] = [
        (.left, .leftMouseDown, .leftMouseUp, .leftMouseDragged),
        (.right, .rightMouseDown, .rightMouseUp, .rightMouseDragged),
        (.center, .otherMouseDown, .otherMouseUp, .otherMouseDragged)]

    func position() -> CGPoint { at ?? CGEvent(source: nil)?.location ?? .zero }

    func move(_ x: Int, _ y: Int) throws {
        try allowed()
        let old = position(), p = CGPoint(x: x, y: y)
        at = p
        let held = buttons.first
        let e = CGEvent(mouseEventSource: source, mouseType: held.map { Self.kinds[$0].3 } ?? .mouseMoved,
                        mouseCursorPosition: p, mouseButton: held.map { Self.kinds[$0].0 } ?? .left)
        e?.flags = modifiers()
        e?.setIntegerValueField(.mouseEventDeltaX, value: Int64(p.x - old.x))
        e?.setIntegerValueField(.mouseEventDeltaY, value: Int64(p.y - old.y))
        if held != nil {
            e?.setIntegerValueField(.mouseEventNumber, value: number)
            e?.setIntegerValueField(.mouseEventClickState, value: clicks)
        }
        try post(e)
    }

    func button(_ b: Int, _ down: Bool) throws {
        guard Self.kinds.indices.contains(b) else { throw Failure("no such button") }
        let k = Self.kinds[b], p = position()
        if down {
            try allowed()
            // like a real mouse: a quick second press on the same spot is a double click
            let again = lastDown.button == b && uptime() - lastDown.time <= NSEvent.doubleClickInterval
                && hypot(lastDown.at.x - p.x, lastDown.at.y - p.y) <= 4
            clicks = again ? clicks + 1 : 1
            lastDown = (uptime(), b, p)
            number += 1
            buttons.insert(b)
        } else if buttons.remove(b) == nil {
            try allowed()  // held by an earlier helper; posting unallowed would prompt
        }
        let e = CGEvent(mouseEventSource: source, mouseType: down ? k.1 : k.2,
                        mouseCursorPosition: p, mouseButton: k.0)
        e?.flags = modifiers()
        e?.setIntegerValueField(.mouseEventNumber, value: number)
        e?.setIntegerValueField(.mouseEventClickState, value: clicks)
        try post(e)
    }

    func wheel(_ notches: Int) throws {
        try allowed()
        let lines = Int32(max(-10000, min(10000, notches))) * LINES_PER_NOTCH
        let e = CGEvent(scrollWheelEvent2Source: source, units: .line, wheelCount: 1,
                        wheel1: lines, wheel2: 0, wheel3: 0)
        e?.location = position()
        e?.flags = modifiers()
        try post(e)
    }

    func modifiers() -> CGEventFlags {
        var f: CGEventFlags = []
        for k in keys { if let m = MODIFIERS[k] { f.insert(m) } }
        return f
    }

    func key(_ code: Int, _ down: Bool) throws {
        guard (0..<128).contains(code) else { throw Failure("no such key") }
        if down || !keys.contains(code) { try allowed() }
        keys.removeAll { $0 == code }
        if down { keys.append(code) }
        let e = CGEvent(keyboardEventSource: source, virtualKey: CGKeyCode(code), keyDown: down)
        // Only what we hold, never what the user happens to hold, plus the mark a
        // real keyboard puts on these keys. macOS keeps the last event's flags, so
        // the release drops the mark: a kept Fn turns the next "e" into Globe+E.
        e?.flags = down ? modifiers().union(KEY_MARKS[code] ?? []) : modifiers()
        try post(e)
    }

    /// Text the layout has no key for (emoji, accents behind a dead key).
    func text(_ s: String) throws {
        try allowed()
        for ch in s {
            let units = Array(String(ch).utf16)
            for down in [true, false] {
                let e = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: down)
                e?.flags = []
                e?.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
                try post(e)
            }
            usleep(2000)
        }
    }

    func releaseAll() {
        for b in buttons { try? button(b, false) }
        for k in keys.reversed() { try? key(k, false) }
    }
}

let KEY_MARKS: [Int: CGEventFlags] = {
    var m: [Int: CGEventFlags] = [:]
    // F1 to F20, Help, Home, Page Up, forward Delete, End, Page Down
    for k in [122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113, 106, 64, 79, 80, 90,
              114, 115, 116, 117, 119, 121] { m[k] = .maskSecondaryFn }
    for k in 123...126 { m[k] = [.maskSecondaryFn, .maskNumericPad] }  // arrows
    for k in [65, 67, 69, 71, 75, 76, 78] + Array(81...89) + [91, 92] { m[k] = .maskNumericPad }
    return m
}()
let MODIFIERS: [Int: CGEventFlags] = [
    55: .maskCommand, 54: .maskCommand, 56: .maskShift, 60: .maskShift,
    58: .maskAlternate, 61: .maskAlternate, 59: .maskControl, 62: .maskControl]

// ---- the stop watcher ----

/// What the user did, as one word for StopLatch, or nil for our own events
/// and for anything that is not a takeover. Never which key.
func classify(_ type: CGEventType, _ e: CGEvent) -> String? {
    if e.getIntegerValueField(.eventSourceUserData) == MAGIC { return nil }
    switch type {
    case .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged:
        let d = abs(e.getIntegerValueField(.mouseEventDeltaX)) + abs(e.getIntegerValueField(.mouseEventDeltaY))
        return d > 0 ? "move \(d)" : nil
    case .leftMouseDown, .rightMouseDown, .otherMouseDown:
        return "input"
    case .scrollWheel:  // a flick keeps scrolling long after the fingers left
        return e.getIntegerValueField(.scrollWheelEventMomentumPhase) == 0 ? "input" : nil
    case .keyDown:
        if e.getIntegerValueField(.keyboardEventAutorepeat) != 0 { return nil }
        switch e.getIntegerValueField(.keyboardEventKeycode) {
        case 53: return "esc"
        case 36, 76: return "enter"
        default: return "key"
        }
    case .flagsChanged:  // a modifier going down, not up
        let code = Int(e.getIntegerValueField(.keyboardEventKeycode))
        guard let m = MODIFIERS[code] ?? (code == 63 ? .maskSecondaryFn : nil) else { return nil }
        return e.flags.contains(m) ? "key" : nil
    default:
        return nil
    }
}

var tap: CFMachPort?

func watch() -> Never {
    let types: [CGEventType] = [.mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged,
                                .leftMouseDown, .rightMouseDown, .otherMouseDown, .scrollWheel,
                                .keyDown, .flagsChanged]
    let mask = types.reduce(CGEventMask(0)) { $0 | (1 << CGEventMask($1.rawValue)) }
    func start() -> Bool {
        if let tap {
            if !CGEvent.tapIsEnabled(tap: tap) { CGEvent.tapEnable(tap: tap, enable: true) }
            if CGEvent.tapIsEnabled(tap: tap) { return true }
            CFMachPortInvalidate(tap)
        }
        guard CGPreflightListenEventAccess() else { tap = nil; return false }  // never prompt here
        tap = CGEvent.tapCreate(tap: .cghidEventTap, place: .headInsertEventTap, options: .listenOnly,
                                eventsOfInterest: mask, callback: { _, type, event, _ in
            if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
                if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
            } else if let word = classify(type, event) {
                write(word)
            }
            return Unmanaged.passUnretained(event)
        }, userInfo: nil)
        guard let tap else { return false }
        CFRunLoopAddSource(CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, tap, 0), .commonModes)
        return CGEvent.tapIsEnabled(tap: tap)
    }
    // once a second, also as a sign of life: the server refuses to act without it
    let beat = Timer(timeInterval: 1, repeats: true) { _ in write(start() ? "watching" : "blind") }
    RunLoop.main.add(beat, forMode: .common)
    beat.fire()
    Thread.detachNewThread { while readLine() != nil {}; exit(0) }  // the server is gone
    RunLoop.main.run()
    exit(0)
}

/// Tests: each stdin line {"type", "key", "flags", "dx", "dy", "ours", ...}
/// becomes an event that is never posted, only shown to classify().
func classifyLines() -> Never {
    while let line = readLine() {
        guard let d = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
              let e = CGEvent(source: nil), let type = CGEventType(rawValue: UInt32(d["type"] as? Int ?? 0))
        else { print("bad"); continue }
        e.type = type
        e.flags = CGEventFlags(rawValue: UInt64(d["flags"] as? Int ?? 0))
        let fields: [(String, CGEventField)] = [
            ("key", .keyboardEventKeycode), ("repeat", .keyboardEventAutorepeat), ("dx", .mouseEventDeltaX),
            ("dy", .mouseEventDeltaY), ("momentum", .scrollWheelEventMomentumPhase)]
        for (name, field) in fields { if let v = d[name] as? Int { e.setIntegerValueField(field, value: Int64(v)) } }
        if d["ours"] as? Bool == true { e.setIntegerValueField(.eventSourceUserData, value: MAGIC) }
        print(classify(type, e) ?? "-")
    }
    exit(0)
}

// ---- pictures ----

/// One ScreenCaptureKit stream of the main display while pictures are being
/// taken: the newest frame is always in memory, against
/// 60-70 ms for each separate screenshot.
final class Screen: NSObject, SCStreamOutput, SCStreamDelegate {
    let cond = NSCondition()
    var stream: SCStream?
    var frame: CVPixelBuffer?
    var tickAt = -10.0                  // the stream says 60 times a second: new picture, or none
    var frames = 0                      // new pictures so far
    var display: CGDirectDisplayID = 0
    var usedAt = uptime()

    func stream(_ s: SCStream, didOutputSampleBuffer b: CMSampleBuffer, of type: SCStreamOutputType) {
        let info = CMSampleBufferGetSampleAttachmentsArray(b, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]]
        let status = (info?.first?[.status] as? Int).flatMap(SCFrameStatus.init(rawValue:))
        cond.lock(); defer { cond.unlock() }
        guard s === stream, status == .complete || status == .idle else { return }
        if status == .complete, let p = CMSampleBufferGetImageBuffer(b) { frame = p; frames += 1 }
        tickAt = uptime()
        cond.broadcast()
    }

    func stream(_ s: SCStream, didStopWithError error: Error) {
        cond.lock(); if s === stream { stream = nil; frame = nil }; cond.unlock()
    }

    func stop() {
        cond.lock(); let s = stream; stream = nil; frame = nil; cond.unlock()
        s?.stopCapture { _ in }
    }

    func start() throws {
        if cond.withLock({ stream != nil }) { return }
        // asking ScreenCaptureKit without the permission would prompt
        guard CGPreflightScreenCaptureAccess() else {
            throw Failure("macOS does not let \(responsibleApp()) see the screen: allow it in System Settings "
                          + "> Privacy & Security > Screen & System Audio Recording, then restart it")
        }
        let id = CGMainDisplayID()
        guard let mode = CGDisplayCopyDisplayMode(id) else { throw Failure("no display") }
        var failure: Error?
        let done = DispatchSemaphore(value: 0)
        Task.detached { [self] in
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
                guard let d = content.displays.first(where: { $0.displayID == id }) else { throw Failure("no display") }
                let c = SCStreamConfiguration()
                c.width = mode.pixelWidth; c.height = mode.pixelHeight
                c.pixelFormat = kCVPixelFormatType_32BGRA
                c.colorSpaceName = CGColorSpace.sRGB
                c.minimumFrameInterval = CMTime(value: 1, timescale: 60)
                c.showsCursor = false
                c.queueDepth = 4
                let s = SCStream(filter: SCContentFilter(display: d, excludingWindows: []), configuration: c, delegate: self)
                try s.addStreamOutput(self, type: .screen, sampleHandlerQueue: DispatchQueue(label: "frames"))
                cond.withLock { stream = s; display = id }
                try await s.startCapture()
            } catch { failure = error; cond.withLock { stream = nil } }
            done.signal()
        }
        if done.wait(timeout: .now() + 4) == .timedOut { throw Failure("the screen capture did not start") }
        if let failure { throw Failure((failure as? Failure)?.text ?? failure.localizedDescription) }
    }

    /// The newest frame, at most 40 ms old.
    func fresh() throws -> CVPixelBuffer {
        usedAt = uptime()
        try start()
        cond.lock(); defer { cond.unlock() }
        let end = Date(timeIntervalSinceNow: 1)
        while frame == nil || uptime() - tickAt > 0.04 {
            if !cond.wait(until: end) {
                throw Failure("no picture from the screen (is it asleep or locked?)")
            }
        }
        return frame!
    }

    /// RGB of a rectangle in points. side 0: one pixel per point (settle and
    /// run_code count on it). side N: all the pixels the display has, scaled
    /// down so that the longest side is at most N.
    func cut(_ p: CVPixelBuffer, _ x: Int, _ y: Int, _ w: Int, _ h: Int, _ side: Int) throws -> (Int, Int, [UInt8]) {
        let b = CGDisplayBounds(display)
        let r = CGRect(x: x, y: y, width: w, height: h).intersection(CGRect(origin: .zero, size: b.size))
        guard r.width >= 1, r.height >= 1 else { throw Failure("capture failed: outside the screen") }
        let k = Double(CVPixelBufferGetWidth(p)) / b.width
        let sx = Int(r.minX * k), sy = Int(r.minY * k), sw = Int(r.width * k), sh = Int(r.height * k)
        var ow = Int(r.width), oh = Int(r.height)
        if side > 0 {
            let f = min(1, Double(side) / Double(max(sw, sh)))
            ow = max(1, Int((Double(sw) * f).rounded())); oh = max(1, Int((Double(sh) * f).rounded()))
        }
        CVPixelBufferLockBaseAddress(p, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(p, .readOnly) }
        let row = CVPixelBufferGetBytesPerRow(p)
        var src = vImage_Buffer(data: CVPixelBufferGetBaseAddress(p)! + sy * row + sx * 4,
                                height: vImagePixelCount(sh), width: vImagePixelCount(sw), rowBytes: row)
        var rgb = [UInt8](repeating: 0, count: ow * oh * 3)
        var err = kvImageNoError
        rgb.withUnsafeMutableBytes { raw in
            var dst = vImage_Buffer(data: raw.baseAddress!, height: vImagePixelCount(oh),
                                    width: vImagePixelCount(ow), rowBytes: ow * 3)
            if (ow, oh) == (sw, sh) {
                err = vImageConvert_BGRA8888toRGB888(&src, &dst, 0)
                return
            }
            var mid = vImage_Buffer()
            err = vImageBuffer_Init(&mid, dst.height, dst.width, 32, 0)
            guard err == kvImageNoError else { return }
            defer { free(mid.data) }
            err = vImageScale_ARGB8888(&src, &mid, nil, 0)  // any four channels
            if err == kvImageNoError { err = vImageConvert_BGRA8888toRGB888(&mid, &dst, 0) }
        }
        guard err == kvImageNoError else { throw Failure("scaling failed (\(err))") }
        return (ow, oh, rgb)
    }

    func wait(_ x: Int, _ y: Int, _ w: Int, _ h: Int, _ timeout: Double) throws -> Bool {
        let before = try cut(fresh(), x, y, w, h, 0).2
        let end = Date(timeIntervalSinceNow: timeout)
        while true {
            cond.lock()
            let seen = frames
            while frames == seen { if !cond.wait(until: end) { cond.unlock(); return false } }
            let p = frame
            cond.unlock()
            guard let p else { throw Failure("the screen capture stopped") }
            if try cut(p, x, y, w, h, 0).2 != before { return true }
        }
    }
}

// ---- serve ----

func serve() -> Never {
    let input = Input(), screen = Screen()
    let quit = { input.releaseAll(); exit(0) }
    var signals: [DispatchSourceSignal] = []
    for s in [SIGTERM, SIGINT, SIGHUP] {
        signal(s, SIG_IGN)
        let d = DispatchSource.makeSignalSource(signal: s, queue: .main)
        d.setEventHandler(handler: quit); d.resume(); signals.append(d)
    }
    // a display was added, removed or resized: the next picture starts afresh
    CGDisplayRegisterReconfigurationCallback({ _, _, p in
        Unmanaged<Screen>.fromOpaque(p!).takeUnretainedValue().stop()
    }, Unmanaged.passUnretained(screen).toOpaque())
    let limit = Double(ProcessInfo.processInfo.environment["QH_MAC_HOLD_LIMIT"] ?? "") ?? HOLD_LIMIT_S
    let timer = Timer(timeInterval: 0.5, repeats: true) { _ in
        if uptime() - input.lastCommand > limit { input.releaseAll() }  // the server hangs
        if uptime() - screen.usedAt > STREAM_IDLE_S { screen.stop() }
    }
    RunLoop.main.add(timer, forMode: .common)

    func data(_ value: Any) { let d = json(value); d.withUnsafeBytes { write("data \(d.count)", $0) } }

    func command(_ name: String, _ rest: String) throws {
        let n = rest.split(separator: " ").compactMap { Int($0) }
        func need(_ count: Int) throws { if n.count != count { throw Failure("bad command") } }
        switch name {
        case "status": data(status())
        case "outputs": data(outputs())
        case "windows": data(windows())
        case "focused": data(focusedWindow())
        case "ids": data(windowIDs())
        case "focus": try need(1); try focus(n[0]); write("ok")
        case "elements": try need(1); data(try elements(n[0]))
        case "layout": data(layoutName())
        case "charmap": data(try charMap(rest.isEmpty ? nil : rest))
        case "cursor":
            let p = CGEvent(source: nil)?.location ?? .zero
            data([Int(p.x), Int(p.y)])
        case "move": try need(2); try input.move(n[0], n[1]); write("ok")
        case "button": try need(2); try input.button(n[0], n[1] != 0); write("ok")
        case "wheel": try need(1); try input.wheel(n[0]); write("ok")
        case "key": try need(2); try input.key(n[0], n[1] != 0); write("ok")
        case "text":
            guard let s = try? JSONSerialization.jsonObject(with: Data(rest.utf8), options: .fragmentsAllowed) as? String
            else { throw Failure("bad text") }
            try input.text(s); write("ok")
        default: throw Failure("unknown command")
        }
    }

    Thread.detachNewThread {
        while let line = readLine() {
            let parts = line.split(separator: " ", maxSplits: 1).map(String.init)
            let name = parts.first ?? "", rest = parts.count > 1 ? parts[1] : ""
            do {
                if name == "grab" || name == "wait" {  // off the main thread: they block
                    let n = rest.split(separator: " ").compactMap { Int($0) }
                    guard n.count == 5 || (name == "grab" && n.count == 4) else { throw Failure("bad command") }
                    if name == "grab" {
                        let (w, h, rgb) = try screen.cut(screen.fresh(), n[0], n[1], n[2], n[3], n.count == 5 ? n[4] : 0)
                        rgb.withUnsafeBytes { write("ok \(w) \(h)", $0) }
                    } else {
                        write(try screen.wait(n[0], n[1], n[2], n[3], Double(n[4]) / 1000) ? "changed" : "timeout")
                    }
                } else {
                    // layouts, windows and events belong to the main thread
                    try DispatchQueue.main.sync { input.lastCommand = uptime(); try command(name, rest) }
                }
            } catch {
                let text = (error as? Failure)?.text ?? error.localizedDescription
                write("err " + text.replacingOccurrences(of: "\n", with: " "))
            }
        }
        DispatchQueue.main.sync(execute: quit)
    }
    RunLoop.main.run()
    exit(0)
}

// ---- popup ----

final class Bubble {
    let view = NSView(), dot = NSView(), cap = NSTextField(labelWithString: ""), capBox = NSView()
    let green = NSColor(srgbRed: 0.18, green: 0.8, blue: 0.44, alpha: 1)

    init() {
        func label(_ s: String, _ size: CGFloat, _ bold: Bool, _ color: NSColor) -> NSTextField {
            let t = NSTextField(labelWithString: s)
            t.font = bold ? .boldSystemFont(ofSize: size) : .systemFont(ofSize: size)
            t.textColor = color
            return t
        }
        view.wantsLayer = true
        view.layer?.backgroundColor = NSColor(srgbRed: 0.05, green: 0.1, blue: 0.07, alpha: 0.95).cgColor
        view.layer?.borderColor = green.cgColor
        view.layer?.borderWidth = 2
        view.layer?.cornerRadius = 22
        for v in [dot, capBox] { v.wantsLayer = true; v.layer?.backgroundColor = green.cgColor }
        dot.layer?.cornerRadius = 5
        capBox.layer?.cornerRadius = 6
        capBox.isHidden = true
        cap.font = .boldSystemFont(ofSize: 14)
        cap.textColor = NSColor(srgbRed: 0.05, green: 0.1, blue: 0.07, alpha: 1)
        capBox.addSubview(cap)
        let row = NSStackView(views: [dot, label("AI is using your mouse", 16, true, .white), capBox,
                                      label("move the mouse or Esc ×2 to stop", 13, false,
                                            NSColor(srgbRed: 0.72, green: 0.78, blue: 0.74, alpha: 1))])
        row.spacing = 12
        view.addSubview(row)
        for v in [view, row, cap, dot, capBox] { v.translatesAutoresizingMaskIntoConstraints = false }
        NSLayoutConstraint.activate([
            dot.widthAnchor.constraint(equalToConstant: 10), dot.heightAnchor.constraint(equalToConstant: 10),
            cap.centerYAnchor.constraint(equalTo: capBox.centerYAnchor),
            cap.leadingAnchor.constraint(equalTo: capBox.leadingAnchor, constant: 9),
            cap.trailingAnchor.constraint(equalTo: capBox.trailingAnchor, constant: -9),
            capBox.heightAnchor.constraint(equalToConstant: 26),
            row.centerYAnchor.constraint(equalTo: view.centerYAnchor),
            row.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 18),
            row.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -18),
            view.heightAnchor.constraint(equalToConstant: 44)])
    }

    func show(_ label: String) { cap.stringValue = label; capBox.isHidden = label.isEmpty }
}

func popup(_ file: String) -> Never {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)  // no Dock icon, never the front app
    let bubble = Bubble()
    if let png = ProcessInfo.processInfo.environment["QH_MAC_POPUP_PNG"] {  // draw to a file, show nothing
        bubble.show("⏎")
        let box = NSView(frame: NSRect(x: 0, y: 0, width: 760, height: 60))
        box.addSubview(bubble.view); box.layoutSubtreeIfNeeded()
        let v = bubble.view
        if let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) {
            v.cacheDisplay(in: v.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: png))
        }
        exit(0)
    }
    let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 760, height: 44),
                        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    panel.level = .statusBar
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.ignoresMouseEvents = true
    panel.hidesOnDeactivate = false
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
    let box = NSView()
    box.addSubview(bubble.view)
    bubble.view.centerXAnchor.constraint(equalTo: box.centerXAnchor).isActive = true
    bubble.view.topAnchor.constraint(equalTo: box.topAnchor).isActive = true
    panel.contentView = box
    var beat = "", serial = "", stale = 0, capUntil = 0.0
    func poll() {
        let l = ((try? String(contentsOfFile: file, encoding: .utf8)) ?? "").components(separatedBy: "\n")
        if l.count < 3 || l[0] == beat { stale += 1 } else { stale = 0 }
        if stale > 50 { exit(0) }  // no change for 5 s: the server died
        bubble.dot.alphaValue = 0.65 + 0.35 * sin(uptime() * 4.5)
        if uptime() > capUntil { bubble.show("") }
        guard l.count >= 3 else { return }
        beat = l[0]
        if l[2] != serial { serial = l[2]; bubble.show(l[1]); capUntil = uptime() + 1.5 }
    }
    // below the menu bar of the main display, the only one the AI uses
    let s = NSScreen.screens.first?.visibleFrame ?? .zero
    panel.setFrameOrigin(NSPoint(x: s.midX - 380, y: s.maxY - 52))
    poll()
    let timer = Timer(timeInterval: 0.1, repeats: true) { _ in poll() }
    RunLoop.main.add(timer, forMode: .common)
    panel.orderFrontRegardless()
    app.run()
    exit(0)
}

signal(SIGPIPE, SIG_IGN)
setvbuf(stdout, nil, _IOLBF, 0)
let arguments = CommandLine.arguments
switch arguments.count > 1 ? arguments[1] : "" {
case "": serve()
case "watch": watch()
case "classify": classifyLines()
case "popup" where arguments.count > 2: popup(arguments[2])
case "ask":
    CGRequestListenEventAccess()
    CGRequestScreenCaptureAccess()
    _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
default:
    fputs("usage: qh-mac [watch | popup FILE | classify | ask]\n", stderr)
    exit(2)
}
