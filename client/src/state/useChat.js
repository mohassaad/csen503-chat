// Connects a ChatStore to React: the component re-renders whenever store.version changes.
import { useSyncExternalStore } from 'react';

export function useChat(store) {
  useSyncExternalStore(store.subscribe, store.getVersion);
  return store;
}
