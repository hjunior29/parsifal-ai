/* The protocol's snowballing: on or off (Conducting shows its tab only then), its directions and how many iterations
   (empty: no limit), each saved as soon as it changes. A change the review's collections do not allow is refused and
   undone here, with the reason. */
$(function () {

  var section = $("#snowballing-section");
  var saved = state();

  function state() {
    return {
      "snowballing": section.find(".js-snowballing").prop("checked") ? "on" : "",
      "snowballing-directions": $("#snowballing-directions").val(),
      "snowballing-iterations": $.trim($("#snowballing-iterations").val())
    };
  }

  function show(values) {
    section.find(".js-snowballing").prop("checked", values["snowballing"] === "on");
    $("#snowballing-directions").val(values["snowballing-directions"]);
    $("#snowballing-iterations").val(values["snowballing-iterations"]);
    section.find(".js-snowballing-settings").toggle(values["snowballing"] === "on");
  }

  function save() {
    var values = state();
    var status = section.find(".js-snowballing-status").removeClass("text-danger").text("Saving…");
    section.find(".js-snowballing-settings").toggle(values["snowballing"] === "on");
    $.ajax({
      url: "/reviews/planning/save_snowballing/",
      type: "post",
      cache: false,
      data: $.extend({
        "review-id": $("#review-id").val(),
        "csrfmiddlewaretoken": $("input[name=csrfmiddlewaretoken]").first().val()
      }, values)
    }).done(function () {
      saved = values;
      status.text("Saved.");
    }).fail(function (xhr) {
      show(saved);
      status.addClass("text-danger").text(xhr.responseText || "Could not save.");
    });
  }

  section.on("change", ".js-snowballing, .js-snowballing-field", save);
});
