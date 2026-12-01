const publisherUrl = "https://kite.zerodha.com/connect/basket";
export const ZERODHA_KITE_PUBLISHER_BATCH_SIZE = 5;

export function getZerodhaPublisherApiKey(loginUrl: string) {
  try {
    return new URL(loginUrl).searchParams.get("api_key")?.trim() || null;
  } catch {
    return null;
  }
}

export function chunkKitePublisherBasket<T>(orders: T[]) {
  const chunks: T[][] = [];
  for (let index = 0; index < orders.length; index += ZERODHA_KITE_PUBLISHER_BATCH_SIZE) {
    chunks.push(orders.slice(index, index + ZERODHA_KITE_PUBLISHER_BATCH_SIZE));
  }
  return chunks;
}

export function postKitePublisherBasket(apiKey: string, orders: readonly object[], targetName: string) {
  const form = document.createElement("form");
  form.method = "post";
  const url = new URL(publisherUrl);
  url.searchParams.set("api_key", apiKey);
  form.action = url.toString();
  form.target = targetName;
  form.hidden = true;
  for (const [name, value] of Object.entries({ api_key: apiKey, data: JSON.stringify(orders) })) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    form.append(input);
  }
  document.body.append(form);
  try {
    form.submit();
  } finally {
    form.remove();
  }
}
