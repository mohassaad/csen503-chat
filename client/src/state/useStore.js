// Connects a ChatStore to React: the component re-renders whenever store.version moves.
import { useSyncExternalStore } from 'react';

export function useStore(store) {
  useSyncExternalStore(store.subscribe, store.getVersion);
  return store;
}
