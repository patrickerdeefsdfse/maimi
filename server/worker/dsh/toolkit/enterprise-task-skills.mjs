import {fileURLToPath} from 'node:url';
import {FileSystemSkillProvider} from '@deepseek-ai/dsh-skill-filesystem';

export const name = 'megmeet-enterprise-task-skills';
export const inject = ['skills'];

export function createEnterpriseSkillProvider(ctx, control) {
  return new FileSystemSkillProvider(ctx, control, {
    providerName: 'megmeet-enterprise-tasks',
    bundledSkillDir: fileURLToPath(new URL('./skills/', import.meta.url)),
    includeDefaultRoots: false,
    watch: false,
  });
}

export function apply(ctx) {
  ctx.skills.registerProvider(control => createEnterpriseSkillProvider(ctx, control));
}
