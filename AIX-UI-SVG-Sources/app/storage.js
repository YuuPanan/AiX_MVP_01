// A blocked Storage getter or a full quota must not interrupt a workspace change.
export let storageLimited = false;

function browserStore(name) {
  const temporary = new Map();
  return {
    getItem(key) {
      if (temporary.has(key)) return temporary.get(key);
      try {
        return window[name].getItem(key);
      } catch {
        storageLimited = true;
        return null;
      }
    },
    setItem(key, value) {
      try {
        window[name].setItem(key, value);
        temporary.delete(key);
      } catch {
        storageLimited = true;
        temporary.set(key, value);
      }
    },
    removeItem(key) {
      temporary.delete(key);
      try {
        window[name].removeItem(key);
      } catch {
        storageLimited = true;
      }
    },
  };
}

export const preferences = browserStore("localStorage");
export const tab = browserStore("sessionStorage");
