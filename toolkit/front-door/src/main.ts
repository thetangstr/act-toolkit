import { loadConfig } from './config.ts';
import { startFrontDoor } from './server.ts';

try {
  const frontDoor = await startFrontDoor(loadConfig(process.env));
  process.stderr.write(`Front door listening at ${frontDoor.url}\n`);
} catch (error) {
  process.stderr.write(`Front door startup failed: ${error instanceof Error ? error.message : 'unexpected error'}\n`);
  process.exitCode = 1;
}
