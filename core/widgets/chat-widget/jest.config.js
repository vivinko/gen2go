module.exports = {
  testEnvironment: 'jsdom',
  setupFilesAfterEnv: ['<rootDir>/src/setupTests.ts'],
  moduleNameMapper: {
    '\\.(css|less|scss|sass)$': 'identity-obj-proxy',
  },
  transform: {
    // uuid はESモジュールだけを配布している。.babelrc は node_modules には効かないので、
    // ここで変換の設定を直接渡してCommonJSにする。
    'node_modules/uuid/.+\\.js$': ['babel-jest', { presets: ['@babel/preset-env'], babelrc: false, configFile: false }],
    '^.+\\.(js|jsx|ts|tsx)$': 'babel-jest',
  },
  testMatch: [
    '<rootDir>/src/**/__tests__/**/*.(js|jsx|ts|tsx)',
    '<rootDir>/src/**/?(*.)(spec|test).(js|jsx|ts|tsx)'
  ],
  moduleFileExtensions: ['js', 'jsx', 'ts', 'tsx', 'json'],
  collectCoverageFrom: [
    'src/**/*.{js,jsx,ts,tsx}',
    '!src/**/*.d.ts',
    '!src/index.tsx',
  ],
  transformIgnorePatterns: [
    'node_modules/(?!(@chatscope|@fortawesome|uuid)/)'
  ],
}
