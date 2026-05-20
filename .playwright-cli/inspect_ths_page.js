async (page) => {
  const collect = () => {
    const listItems = [...document.querySelectorAll('[role="listitem"]')].map((el) => ({
      text: (el.textContent || "").trim(),
      className: el.className,
      dataset: { ...el.dataset },
      html: el.outerHTML.slice(0, 400),
    }));

    const inputs = [...document.querySelectorAll('input, textarea')].map((el) => ({
      placeholder: el.getAttribute("placeholder"),
      value: el.value,
      className: el.className,
      role: el.getAttribute("role"),
      ariaLabel: el.getAttribute("aria-label"),
    }));

    return {
      url: location.href,
      title: document.title,
      listItems,
      inputs,
      bodyText: document.body.innerText.slice(0, 3000),
    };
  };

  return JSON.stringify(await page.evaluate(collect));
}
