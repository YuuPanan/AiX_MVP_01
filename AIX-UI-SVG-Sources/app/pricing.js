import { msg, amount, setText } from "./i18n.js";

export const price = (value) => String(value).replace(/(\.\d*?[1-9])0+$/, '$1').replace(/\.0+$/, '');

export const discrete = new Set(['TOKEN','INPUT_TOKEN','OUTPUT_TOKEN','IMAGE','REQUEST','INSTANCE']);

export const usageUnits = {
  GPU_HOUR: msg("unit.gpu_hour"), INSTANCE: msg("unit.instance"), RESERVATION: msg("unit.period"), SERVICE: msg("unit.service"),
  INPUT_TOKEN: msg("unit.input_token"), OUTPUT_TOKEN: msg("unit.output_token"), TOKEN: "Token", REQUEST: msg("unit.api_call"),
  IMAGE: msg("unit.image"), SECOND: msg("unit.second"),
};

// Match the server's eight-place catalog price and three-place quantity, rounding before fees.
export function fixedDigits(value, places) {
  const [whole, fraction = ''] = String(value).split('.');
  return BigInt(whole + fraction.padEnd(places, '0'));
}

export function quoteCents(unitPrice, quantity) {
  const subtotal = fixedDigits(unitPrice, 8) * fixedDigits(quantity, 3);
  return (subtotal + 500000000n) / 1000000000n;
}

export function bindEstimate(form, product, scheduled) {
  const fields = form.elements;
  const quantity = scheduled ? [fields.gpu_count, fields.duration_hours] : [fields.quantity];
  if (!scheduled) fields.quantity.max = '999999999.999';
  const estimate = form.querySelector('[data-quote-estimate]');
  const steps = form.querySelectorAll('[data-step]');
  function update() {
    for (const button of steps) {
      const count = fields.gpu_count;
      button.disabled = Number(button.dataset.step) < 0
        ? count.valueAsNumber <= Number(count.min) : count.valueAsNumber >= Number(count.max);
    }
    if (quantity.some(input => !input.validity.valid || !input.value)) {
      setText(estimate, msg("estimate.incomplete"));
      return;
    }
    const count = quantity.reduce((n, input) => n * input.valueAsNumber, 1);
    const cents = quoteCents(product.unit_price, count.toFixed(3));
    const decimals = String(cents % 100n).padStart(2, '0').replace(/0+$/, '');
    const value = String(cents / 100n) + (decimals ? '.' + decimals : '');
    setText(estimate, cents ? amount(value, product.currency) : msg("estimate.below_minimum", { currency: product.currency }));
  }
  for (const button of steps) button.addEventListener('click', () => {
    const count = fields.gpu_count;
    count.stepUp(Number(button.dataset.step));
    count.dispatchEvent(new Event('input', { bubbles: true }));
  });
  form.addEventListener('input', update);
  update();
}

export function localTime(iso) {
  const dt = new Date(iso);
  return new Date(dt.getTime() - dt.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

const periodStart = () => new Date(Date.now() + 48 * 3600000).toISOString();

export function usageFields(values, market) {
  const input = (name, label, initial, max, min = 0) => `<label>${label}
    <input name="${name}" type="number" min="${min}" max="${max}" step="1" value="${values[name] ?? initial}" required></label>`;
  return `${market === "COMPUTE" ? "" :
    input("monthly_input",msg("store.monthly_in") + " · Token",100000000,999999999999999) +
    input("monthly_output",msg("store.monthly_out") + " · Token",20000000,999999999999999)}
    ${market === "TOKEN_API" ? "" :
      input("gpu_count",msg("product.count"),1,10000,1) +
      input("duration_hours",msg("rfq.hours"),720,2160,1) +
      `<label>${msg("rfq.local_start")}<input name="starts_at" type="datetime-local" value="${localTime(values.starts_at || periodStart())}" required></label>`}`;
}

export function readUsage(form) {
  const data = Object.fromEntries(new FormData(form));
  if (!form.checkValidity()) throw new Error(msg("error.range"));
  for (const key of ["monthly_input","monthly_output","gpu_count","duration_hours"]) {
    if (key in data) data[key] = String(Number(data[key]));
  }
  if (data.starts_at) {
    if (!(Date.parse(data.starts_at) > Date.now())) throw new Error(msg("store.rental_future"));
    data.starts_at = new Date(data.starts_at).toISOString();
  }
  return data;
}

export function rentalCost(p, values) {
  if (p?.unit !== "GPU_HOUR" || !values.gpu_count || !values.duration_hours) return null;
  const cents = quoteCents(p.unit_price, String(Number(values.gpu_count) * Number(values.duration_hours)));
  return `${cents / 100n}.${String(cents % 100n).padStart(2,"0")}`;
}
