/**
 * Footer & Band Transitions
 * Keeps lower sections crisp and immediately readable on scroll while
 * supporting SPA page transitions from page-transitions.js.
 */
class FooterAnimations {
  constructor() {
    this.elements = [];
    this.init();
  }

  init() {
    this.injectStyles();
    const bind = () => this.collectElements();
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", bind);
    } else {
      bind();
    }

    document.addEventListener("pageTransitionStart", () => {
      this.elements.forEach((el) => el && el.classList.add("footer-transitioning"));
    });

    document.addEventListener("pageTransitionComplete", () => {
      this.collectElements();
      this.elements.forEach((el) => {
        if (!el) return;
        el.classList.remove("footer-transitioning");
        el.classList.add("footer-animated");
      });
    });
  }

  collectElements() {
    this.elements = [
      document.querySelector(".sponsors-band-container"),
      document.querySelector(".newsletter-section"),
      document.querySelector(".footer"),
    ].filter(Boolean);
    this.elements.forEach((el) => el.classList.add("footer-animated"));
  }

  injectStyles() {
    if (document.getElementById("footer-animation-styles")) return;
    const style = document.createElement("style");
    style.id = "footer-animation-styles";
    style.textContent = `
      .newsletter-section,
      .sponsors-band-container,
      .footer {
        opacity: 1;
        transition: opacity 180ms cubic-bezier(0.22, 1, 0.36, 1);
      }
      .newsletter-section.footer-transitioning,
      .sponsors-band-container.footer-transitioning,
      .footer.footer-transitioning {
        opacity: 0;
      }
    `;
    document.head.appendChild(style);
  }
}

window.footerAnimations = new FooterAnimations();
