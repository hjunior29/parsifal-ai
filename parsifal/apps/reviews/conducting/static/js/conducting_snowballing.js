/* Snowballing: the Import window of a seed and direction (its file, or none listed), and the confirmation before a
   collection is deleted with the studies it brought in. */
$(function () {

  $(".js-snowballing-import").click(function () {
    var button = $(this);
    var modal = $("#snowballing-import");
    var direction = button.attr("data-direction");
    var text = modal.find(".js-direction-text");
    modal.find(".js-seed").val(button.attr("data-seed-id"));
    modal.find(".js-direction").val(direction);
    modal.find(".js-seed-title").text(button.attr("data-title"));
    text.text(text.attr("data-" + direction));
    modal.find("input[type=file]").val("").prop("disabled", false);
    modal.find(".js-none-found").prop("checked", false);
    modal.modal("show");
  });

  $("#snowballing-import").on("shown.bs.modal", function () {
    $("#snowballing-tool").focus();
  });

  $(".js-none-found").change(function () {
    $("#snowballing-file").prop("disabled", this.checked);
  });

  $(".js-delete-collection").submit(function () {
    var studies = parseInt($(this).attr("data-studies"), 10) || 0;
    var message = "Delete this collection";
    if (studies) {
      message += " and the " + studies + " stud" + (studies === 1 ? "y" : "ies") + " it brought in";
    }
    return window.confirm(message + "?\n\nOnly while none of them has been screened. This cannot be undone.");
  });
});
