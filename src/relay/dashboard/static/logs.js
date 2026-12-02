// Follows the log tail: appends each line the stream sends, and says how the tail stands,
// in the page's one statement of it, whenever that changes. Every value is put on the
// page as text, never as markup.
(function () {
  "use strict";
  var tail = document.getElementById("tail");
  if (!tail || !tail.dataset.stream || !window.EventSource) { return; }
  var lines = tail.firstElementChild;
  var standing = document.getElementById("standing");
  var live = document.getElementById("live");
  var removed = document.getElementById("removed");
  var project = standing ? standing.dataset.project : "";
  // The most lines the page keeps, and how many older ones it already does not show:
  // both as the page was made. Each line shown is one element, and one is removed for
  // each one added past the most.
  var MOST = Number(tail.dataset.most) || 2000;
  var gone = Number(tail.dataset.older) || 0;

  function say(text, command) {
    if (!standing) { return; }
    standing.textContent = text + " ";
    if (command) {
      var code = document.createElement("code");
      code.textContent = command;
      standing.appendChild(code);
    }
  }

  var source = new EventSource(tail.dataset.stream);
  source.addEventListener("line", function (message) {
    var line = document.createElement("span");
    line.textContent = JSON.parse(message.data).text + "\n";
    lines.appendChild(line);
    while (lines.children.length > MOST) {
      lines.removeChild(lines.firstElementChild);
      gone += 1;
    }
    if (gone && removed) {
      removed.textContent = gone + " older line(s) are not shown on this page.";
    }
  });
  source.addEventListener("tail", function (message) {
    var said = JSON.parse(message.data);
    var session = said.session;
    if (said.state === "off") {
      say("The tail is off: nothing more is shown, and what is above was shown while it was on. Turn it on at a terminal:",
          "relay logs on --project " + project);
    } else if (said.state === "unreadable" && !session) {
      say("The tail cannot be read: " + said.why + ".");
    } else if (said.state === "unreadable") {
      say("The tail is on at the " + session.level + " level until " + session.ends_at +
          ", and its lines cannot be read just now: " + said.why + ".");
    } else {
      say("The tail is on at the " + session.level + " level, as session " + session.revision +
          ", enabled by " + session.enabled_by + ", until " + session.ends_at +
          ". Turn it off at a terminal:", "relay logs off --project " + project);
    }
    if (live) {
      live.textContent = said.replaced
        ? "The tail's session or its lines changed: part of it is not shown, and what follows is what there is now."
        : "Following the tail.";
    }
  });
  source.onerror = function () { if (live) { live.textContent = "Reconnecting to the tail."; } };
}());
