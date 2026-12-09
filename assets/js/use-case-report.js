const form = document.querySelector("#report");
const titleField = document.querySelector("#case-title");
// The native input uses pattern validation. Enhance it for multiline reports.
const nativeStory = document.querySelector("#case-story");
const story = document.createElement("textarea");
story.id = nativeStory.id;
story.name = nativeStory.name;
story.required = true;
story.rows = 4;
story.placeholder = nativeStory.placeholder;
story.setAttribute("aria-describedby", nativeStory.getAttribute("aria-describedby"));
story.value = nativeStory.value;
nativeStory.replaceWith(story);
const company = document.querySelector("#case-company");
const review = document.querySelector("#review-link");
const nativeReview = document.querySelector("#native-review");
const address = document.querySelector("#review-address");
const save = document.querySelector("#save-draft");
const status = form.querySelector("output");
const longReport = document.querySelector("#case-long");
const copy = document.querySelector("#case-copy");

const reviewLinks = [review, document.querySelector("#direct-review"), longReport.querySelector("a")];

function updateReviewLink() {
  const title = titleField.value.trim();
  const body = story.value.trim();
  story.setCustomValidity(body ? "" : "Enter a report description.");
  const ready = Boolean(title && body);
  nativeReview.hidden = ready;
  review.hidden = !ready;
  address.closest("details").hidden = !ready;
  if (!ready) {
    for (const link of reviewLinks) link.removeAttribute("href");
    address.value = "";
    longReport.hidden = true;
    copy.value = "";
    return;
  }
  const name = company.value.trim();
  const text = name ? body + "\n\nCompany: " + name : body;
  const url = new URL(form.action);
  url.search = new URLSearchParams(new FormData(form));
  url.searchParams.set(titleField.name, title);
  url.searchParams.set(story.name, text);

  const tooLong = url.href.length > 6000;
  if (tooLong) url.searchParams.delete(story.name);
  copy.value = tooLong ? text : "";
  longReport.hidden = !tooLong;
  for (const link of reviewLinks) link.href = url.href;
  address.value = url.href;
}

form.addEventListener("input", () => {
  status.textContent = "";
  updateReviewLink();
});
window.addEventListener("pageshow", updateReviewLink);
review.addEventListener("click", (event) => {
  updateReviewLink();
  if (!form.reportValidity()) {
    event.preventDefault();
  } else if (!longReport.hidden) {
    event.preventDefault();
    copy.focus();
    copy.select();
  }
});
form.addEventListener("submit", (event) => {
  event.preventDefault();
  review.click();
});
address.addEventListener("focus", () => address.select());

save.addEventListener("click", () => {
  updateReviewLink();
  if (!form.reportValidity()) return;

  const body = story.value.trim();
  const title = titleField.value.trim();
  const frontMatter = { title, draft: true };
  const name = company.value.trim();
  if (name) frontMatter.params = { company: name };
  const metadata = JSON.stringify(frontMatter, null, 2);
  const url = URL.createObjectURL(new Blob([metadata, "\n\n", body, "\n"], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  let slug = title.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "");
  // Reserve eight bytes for "case-" and ".md" on filesystems with a 255-byte limit.
  if (new TextEncoder().encode(slug).length > 247) {
    slug = Array.from(slug).slice(0, 60).join("").replace(/-$/, "");
  }
  link.href = url;
  link.download = "case-" + (slug || "report") + ".md";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  status.textContent = "Markdown draft downloaded.";
});

updateReviewLink();
company.closest(".case-company").hidden = false;
document.querySelector("#company-in-story").hidden = true;
save.hidden = false;
