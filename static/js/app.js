document.addEventListener("DOMContentLoaded", function () {

  // ---- Currency formatting ----
  function formatCurrency(n) {
    return "$" + Number(n).toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  // ---- Payout calculation (American odds) ----
  function calcPayout(amount, odds) {
    if (!amount || amount <= 0 || !odds) return 0;
    if (odds < 0) return amount * (100 / Math.abs(odds)) + amount;
    return amount * (odds / 100) + amount;
  }

  // ---- Game page: payout + odds selection ----
  var amountInput = document.getElementById("bet-amount");
  var payoutEl = document.getElementById("potential-payout");
  var oddsRadios = document.querySelectorAll('input[name="selection"]');

  function getSelectedOdds() {
    for (var i = 0; i < oddsRadios.length; i++) {
      if (oddsRadios[i].checked) {
        return parseInt(oddsRadios[i].dataset.odds, 10);
      }
    }
    return null;
  }

  function updatePayout() {
    if (!amountInput || !payoutEl) return;
    var amount = parseFloat(amountInput.value) || 0;
    var odds = getSelectedOdds();
    if (odds === null || amount <= 0) {
      payoutEl.textContent = "$0.00";
      return;
    }
    payoutEl.textContent = formatCurrency(calcPayout(amount, odds));
  }

  if (amountInput) {
    amountInput.addEventListener("input", updatePayout);
  }

  oddsRadios.forEach(function (radio) {
    radio.addEventListener("change", function () {
      // highlight the parent label
      document.querySelectorAll(".odds-btn").forEach(function (btn) {
        btn.classList.remove("selected");
      });
      var label = this.closest("label");
      if (label) {
        var btn = label.querySelector(".odds-btn") || label;
        btn.classList.add("selected");
      }
      updatePayout();
    });
  });

  // ---- Quick amount buttons ----
  document.addEventListener("click", function (e) {
    if (e.target.classList.contains("quick-amount")) {
      e.preventDefault();
      var val = e.target.dataset.amount;
      if (amountInput && val) {
        if (val === "max") {
          var balEl = document.getElementById("user-balance-val");
          if (balEl) amountInput.value = balEl.textContent.replace(/[^0-9.]/g, "");
        } else {
          amountInput.value = val;
        }
        amountInput.dispatchEvent(new Event("input"));
      }
    }
  });

  // ---- Flash auto-dismiss ----
  var flashes = document.querySelectorAll(".flash");
  flashes.forEach(function (flash) {
    setTimeout(function () {
      flash.style.opacity = "0";
      setTimeout(function () { flash.remove(); }, 400);
    }, 3000);
  });

  // ---- Reload confirm ----
  var reloadForm = document.getElementById("reload-form");
  if (reloadForm) {
    reloadForm.addEventListener("submit", function (e) {
      var ok = confirm(
        "Are you sure you want to reload $100,000?\n\n" +
        "This will mark your account as non-pure and you won't appear on the Pure Bankroll leaderboard."
      );
      if (!ok) e.preventDefault();
    });
  }

  // ---- Mobile nav toggle ----
  var toggle = document.getElementById("mobile-toggle");
  var navLinks = document.getElementById("nav-links");
  if (toggle && navLinks) {
    toggle.addEventListener("click", function () {
      navLinks.classList.toggle("open");
    });
  }

  // ---- Format all static currency elements ----
  document.querySelectorAll("[data-currency]").forEach(function (el) {
    var raw = parseFloat(el.dataset.currency);
    if (!isNaN(raw)) el.textContent = formatCurrency(raw);
  });

  // ---- Initial payout calc if a selection is already checked ----
  updatePayout();
});
