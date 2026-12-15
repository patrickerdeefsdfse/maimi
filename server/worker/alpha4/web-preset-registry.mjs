// Packaged alongside the unmodified 0.3.0-rc.2 registry in the cloud chat image.
import NativeRegistry, {agentPresetProjectionDefinition as projection} from './index.js';
export * from './index.js';

const currentPreset = id => id === 'ptc' ? 'standard' : id;
// Apply the same mapping to snapshots, forks, model composition and the UI.
// PG retains its original creation header and selection events for audit.
const nativeInit = projection.init;
const nativeApply = projection.apply;
projection.init = header => currentPreset(nativeInit(header));
projection.apply = (state, event) => currentPreset(nativeApply(state, event));
projection.stateVersion++;

export class AgentPresetRegistry extends NativeRegistry {
  get defaultId() {
    return currentPreset(super.defaultId);
  }

  async register(definition) {
    // Includes named definitions from older saved Web profiles.
    if (definition.id === 'ptc') return async () => {};
    return super.register(definition);
  }
}

export default AgentPresetRegistry;
