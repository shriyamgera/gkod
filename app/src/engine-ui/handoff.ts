// A request handed to the maker by another screen: the home page's "Only my fine-tuned model" sends the visitor's
// words there, with our model in this browser as the engine. The maker takes it once, when it opens.

let pending: string | null = null;

export const makerHandoff = {
  set(request: string) {
    pending = request;
  },
  take(): string | null {
    const request = pending;
    pending = null;
    return request;
  },
};
