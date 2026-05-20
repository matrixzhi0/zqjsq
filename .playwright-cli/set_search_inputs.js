async (page) => {
  const targetKeyword = "230003.IB";
  const metricKeyword = "收益率";

  await page.evaluate(
    ({ targetKeyword, metricKeyword }) => {
      const inputs = [...document.querySelectorAll("input.search-input_box")];
      const values = [targetKeyword, metricKeyword];
      inputs.forEach((input, index) => {
        const value = values[index] ?? "";
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
        setter?.call(input, value);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      });
    },
    { targetKeyword, metricKeyword }
  );

  await page.waitForTimeout(1500);

  return JSON.stringify(
    await page.evaluate(() => ({
      bodyText: document.body.innerText.slice(0, 5000),
    }))
  );
}
