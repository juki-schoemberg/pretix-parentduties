/* pretix-parentduties – checkout step.
   Shows the details of an option (e.g. the sibling's order code) only while it is selected and hides
   "Who will help?" while only an alternative is selected. presale.css does the same with :has();
   this script covers browsers without it. Loaded as a file: pretix' CSP blocks inline scripts. */
(function () {
    "use strict";

    function update(form) {
        var slotChecked = false;
        var altChecked = false;
        form.querySelectorAll('input[name="parentduties-duty"]').forEach(function (input) {
            var alt = input.closest(".parentduties-alt");
            if (alt) {
                alt.querySelectorAll(".parentduties-alt-detail").forEach(function (detail) {
                    detail.hidden = !input.checked;
                });
                altChecked = altChecked || input.checked;
            } else {
                slotChecked = slotChecked || input.checked;
            }
        });
        form.querySelectorAll(".parentduties-helper").forEach(function (helper) {
            helper.hidden = altChecked && !slotChecked;
        });
    }

    function init() {
        document.querySelectorAll("form.parentduties-step").forEach(function (form) {
            form.addEventListener("change", function (e) {
                if (e.target && e.target.name === "parentduties-duty") {
                    update(form);
                }
            });
            update(form);
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
