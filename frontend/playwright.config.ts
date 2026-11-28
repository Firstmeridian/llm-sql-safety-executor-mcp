import {defineConfig} from '@playwright/test';
export default defineConfig({testDir:'tests',testMatch:'viewer.spec.ts',workers:1,maxFailures:1,timeout:30000,use:{headless:true,launchOptions:{executablePath:process.env.APPS_TEST_CHROMIUM}},reporter:[['list'],['json',{outputFile:'test-results/browser-report.json'}]],webServer:{command:'node tests/serve.mjs',port:4173,reuseExistingServer:false}});
