import QtQuick
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Ferry: the state of your ticket pipeline in the Omarchy bar.
//
//   A single dot. Dot colour: red = needs you or failed, accent = ready, plain = running.
//   The tooltip lists each ticket.
//
// Click opens the dashboard in your terminal (or the first-run setup if Ferry isn't configured yet).
// Middle/right click refreshes now. Hover lists the tickets.
//
//   omarchy bar set io.github.atomosdovini.ferry interval 10     # seconds between checks (3-300)
BarWidget {
  id: root
  moduleName: "io.github.atomosdovini.ferry"

  // The plugin folder, resolved from this file. A path that could break out of shell quoting is refused.
  readonly property string dir: Qt.resolvedUrl(".").toString().replace(/^file:\/\//, "").replace(/\/$/, "")
  readonly property bool safeDir: dir.length > 0 && dir.indexOf("'") < 0
  readonly property int interval: Math.max(3, Math.min(300, Number(setting("interval", 10)) || 10))

  property bool configured: true
  property bool failed: false
  property var counts: ({ running: 0, needs_input: 0, ready: 0, problem: 0 })
  property var tickets: []

  readonly property int total: counts.running + counts.needs_input + counts.ready + counts.problem
  readonly property color fg: root.bar ? root.bar.barForeground : Commons.Color.foreground
  readonly property color tone: counts.problem + counts.needs_input > 0 ? Commons.Color.urgent
    : counts.ready > 0 ? Commons.Color.accent : fg

  function label(t) {
    var mark = { running: "▸", needs_input: "◆", ready: "✓", problem: "▲" }[t.group] || "·"
    var line = mark + " " + t.key + "  " + String(t.state).replace(/_/g, " ").toLowerCase()
    if (t.summary) line += "  —  " + String(t.summary).replace(/[<>&]/g, " ").slice(0, 60)
    return line
  }

  function details() {
    if (!safeDir) return "Ferry: the plugin folder path has an unsupported character"
    if (failed) return "Ferry: can't read status (is python3 installed?)"
    if (!configured) return "Ferry isn't configured yet.\nClick to run the setup."
    if (tickets.length === 0) return "No tickets in flight.\nClick to open the dashboard."
    var lines = []
    for (var i = 0; i < tickets.length && i < 12; i++) lines.push(label(tickets[i]))
    lines.push("\nClick: dashboard · Middle click: refresh")
    return lines.join("\n")
  }

  property double lastOpen: 0

  // One dashboard only: focus the open window instead of starting another.
  // The time check stops a fast double click before the window exists.
  function open() {
    if (!safeDir || !root.bar) return
    var now = Date.now()
    if (now - lastOpen < 1500) return
    lastOpen = now
    var ferry = "'" + dir + "/ferry'"
    root.bar.run("omarchy-launch-or-focus-tui --app-id=io.github.atomosdovini.ferry " + ferry + (configured ? " tui" : " setup"))
  }

  function refresh() {
    if (!safeDir) return
    if (status.running) return
    status.running = true
  }

  Process {
    id: status
    command: ["sh", "-c", "exec \"$1\" status --json", "sh", root.dir + "/ferry"]
    stdout: StdioCollector {
      id: output
      waitForEnd: true
    }
    onExited: function(exitCode) {
      var reply = null
      try { reply = JSON.parse(output.text) } catch (e) {}
      if (exitCode === 0 && reply && reply.counts) {
        root.failed = false
        root.configured = reply.configured !== false
        root.counts = reply.counts
        root.tickets = reply.tickets || []
      } else {
        root.failed = true
      }
    }
  }

  Timer {
    interval: root.interval * 1000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    labelVisible: false
    text: ""
    fixedWidth: root.vertical ? -1 : Math.ceil(row.implicitWidth + root.scaledMargin * 2)
    fontSize: root.vertical ? Style.font.caption : Style.font.body
    dimmed: root.failed || (root.configured && root.total === 0)
    tooltipText: root.details()
    onPressed: function(b) {
      if (b === Qt.MiddleButton || b === Qt.RightButton) root.refresh()
      else root.open()
    }
  }

  readonly property real scaledMargin: Style.spaceReal(button.horizontalMargin)

  // Only a dot, in theme colours. Solid = tickets open (colour = most urgent state). Dim ring = nothing open.
  Row {
    id: row
    anchors.centerIn: parent
    opacity: root.failed ? 0.45 : 1

    Rectangle {
      id: dot
      readonly property bool active: root.configured && root.total > 0
      width: Style.spaceReal(9)
      height: width
      radius: width / 2
      color: active ? root.tone : "transparent"
      border.width: active ? 0 : Math.max(1, Style.spaceReal(1.5))
      border.color: root.configured ? root.fg : Commons.Color.accent
      opacity: active ? 1 : 0.4
      SequentialAnimation on opacity {
        running: dot.active && root.tone === root.fg
        loops: Animation.Infinite
        NumberAnimation { to: 0.35; duration: 900 }
        NumberAnimation { to: 1; duration: 900 }
      }
    }
  }
}
