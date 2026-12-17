/* Drag and drop of files, besides the buttons that choose them.

   $.parsifal.dropFiles(selector, {accept, onFile, hint}) makes the elements that match ``selector`` (now or later:
   the events are delegated) take a file dropped on them: ``onFile.call(element, file)``; ``accept`` is an input's
   accept list (".pdf,application/pdf"), checked first; ``hint`` (or the element's data-drop-hint) is shown over the
   element while a file is dragged over it. The innermost zone under the pointer takes the file.

   Every element with the class js-drop is a zone already: a file dropped on it goes to its file input (the one
   inside it, or data-drop-input, a selector) as if chosen with the button, its ``change`` handlers run as they do.

   Dropped anywhere else, a file is ignored: the browser does not leave the page to open it. */
(function ($) {

  'use strict';

  var zones = [];
  var over = null;

  function types(event) {
    var transfer = event.originalEvent.dataTransfer;
    return transfer ? Array.prototype.slice.call(transfer.types || []) : [];
  }

  function hasFiles(event) {
    return types(event).indexOf("Files") >= 0;
  }

  // A link dragged in from elsewhere (a PDF's tab, its address): no file to send.
  function hasOnlyLink(event) {
    var list = types(event);
    return list.indexOf("Files") < 0 && list.indexOf("text/uri-list") >= 0;
  }

  // The innermost zone that holds ``target``: {zone, element}, or null.
  function zoneAt(target) {
    var found = null;
    $.each(zones, function (i, zone) {
      var element = $(target).closest(zone.selector);
      if (element.length && (!found || $.contains(found.element[0], element[0]))) {
        found = {zone: zone, element: element};
      }
    });
    return found;
  }

  function setOver(element) {
    if (over && (!element || over[0] !== element[0])) {
      over.removeClass("drop-over");
    }
    over = element;
    if (over) { over.addClass("drop-over"); }
  }

  function accepts(file, accept) {
    if (!accept) { return true; }
    var name = (file.name || "").toLowerCase();
    var type = (file.type || "").toLowerCase();
    return $.grep(accept.split(","), function (item) {
      item = $.trim(item).toLowerCase();
      if (!item) { return false; }
      if (item.charAt(0) === ".") { return name.slice(-item.length) === item; }
      if (item.slice(-2) === "/*") { return type.indexOf(item.slice(0, -1)) === 0; }
      return type === item;
    }).length > 0;
  }

  function described(accept) {
    var extensions = $.grep((accept || "").split(","), function (item) { return $.trim(item).charAt(0) === "."; });
    return extensions.length ? $.map(extensions, $.trim).join(" or ") : "this kind of file";
  }

  $(document).on("dragover", function (event) {
    var hit = (hasFiles(event) || hasOnlyLink(event)) ? zoneAt(event.target) : null;
    if (!hasFiles(event) && !hit) { return; }
    event.preventDefault();  // a file dropped outside a zone must not open in place of the page
    if (hit) {
      var hint = hit.element.attr("data-drop-hint") || hit.zone.hint;
      if (hint && !hit.element.attr("data-drop-hint")) { hit.element.attr("data-drop-hint", hint); }
    }
    setOver(hit ? hit.element : null);
    event.originalEvent.dataTransfer.dropEffect = hit ? "copy" : "none";
  });

  $(document).on("dragleave", function (event) {
    // Out of the window (no element entered): nothing is under the pointer any more.
    if (!event.originalEvent.relatedTarget) { setOver(null); }
  });

  $(document).on("drop dragend", function (event) {
    var hit = event.type === "drop" ? zoneAt(event.target) : null;
    setOver(null);
    if (event.type !== "drop" || !(hasFiles(event) || (hit && hasOnlyLink(event)))) { return; }
    event.preventDefault();
    if (!hit) { return; }
    var files = event.originalEvent.dataTransfer.files;
    if (!files || !files.length) {
      $.parsifal.alert("Drop the file itself",
        "A link or a browser tab does not bring the file. Download it, then drag it from the downloads list " +
        "(or from the Finder) and drop it here.");
      return;
    }
    if (files.length > 1) {
      $.parsifal.alert("One file at a time", "Drop a single file here.");
      return;
    }
    if (!accepts(files[0], hit.zone.accept)) {
      $.parsifal.alert("Not the right kind of file",
        "“" + files[0].name + "” is not accepted here: drop " + described(hit.zone.accept) + ".");
      return;
    }
    hit.zone.onFile.call(hit.element[0], files[0]);
  });

  $.parsifal = $.parsifal || {};

  $.parsifal.dropFiles = function (selector, options) {
    zones.push($.extend({selector: selector, accept: "", hint: ""}, options));
  };

  /* The js-drop zones: the file goes to their input, as chosen with its button. */
  function inputOf(element) {
    var selector = $(element).attr("data-drop-input");
    return selector ? $(selector).first() : $(element).find("input[type=file]").first();
  }

  $.parsifal.dropFiles(".js-drop", {
    accept: "",
    onFile: function (file) {
      var input = inputOf(this);
      var accept = input.attr("accept");
      if (accept && !accepts(file, accept)) {
        $.parsifal.alert("Not the right kind of file",
          "“" + file.name + "” is not accepted here: drop " + described(accept) + ".");
        return;
      }
      var transfer = new DataTransfer();
      transfer.items.add(file);
      input[0].files = transfer.files;
      $(this).find(".js-drop-name").text(file.name);
      input.trigger("change");
    }
  });

  $(document).on("change", ".js-drop input[type=file]", function () {
    $(this).closest(".js-drop").find(".js-drop-name").text(this.files.length ? this.files[0].name : "");
  });

})(jQuery);
