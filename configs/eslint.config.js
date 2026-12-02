import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { defineConfig, globalIgnores } from 'eslint/config'
import pluginSecurity from 'eslint-plugin-security'

// The TypeScript and security rules apply to every package. A package that
// depends on vue (package.json next to this file) also gets eslint-plugin-vue
// and @vue/eslint-config-typescript, imported only then, so a package without
// Vue needs neither; it takes its TypeScript rules from typescript-eslint.
const ignores = globalIgnores([
  '**/dist/**',
  '**/dist-ssr/**',
  '**/node_modules/**',
  '**/coverage/**',
  '**/build/**',
])

function usesVue() {
  try {
    const pkg = JSON.parse(readFileSync(join(import.meta.dirname, 'package.json'), 'utf8'))
    return ['dependencies', 'devDependencies', 'peerDependencies'].some(
      (field) => pkg[field] && Object.hasOwn(pkg[field], 'vue')
    )
  } catch {
    return false
  }
}

let config
if (usesVue()) {
  const { default: pluginVue } = await import('eslint-plugin-vue')
  const { defineConfigWithVueTs, vueTsConfigs } = await import('@vue/eslint-config-typescript')
  config = defineConfigWithVueTs(
    ignores,
    {
      files: ['**/*.{js,jsx,mjs,cjs,ts,tsx,mts,cts,vue}'],
    },
    pluginVue.configs['flat/essential'],
    vueTsConfigs.recommended,
    pluginSecurity.configs.recommended,
    {
      rules: {
        'vue/multi-word-component-names': 'off',
      },
    }
  )
} else {
  const { default: tseslint } = await import('typescript-eslint')
  config = defineConfig(
    ignores,
    {
      files: ['**/*.{js,jsx,mjs,cjs,ts,tsx,mts,cts}'],
    },
    tseslint.configs.recommended,
    pluginSecurity.configs.recommended
  )
}

export default config
