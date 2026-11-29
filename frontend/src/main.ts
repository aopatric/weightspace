import { loadLevels } from './levels';

/**
 * bootstraps the temporary frontend skeleton until the full UI is ported.
 */
function main(): void {
  const root = document.getElementById('app');
  if (!root) {
    return;
  }
  const levels = loadLevels();
  const status = root.querySelector('p');
  if (status) {
    status.textContent = `loaded ${levels.length} levels.`;
  }
}

main();
