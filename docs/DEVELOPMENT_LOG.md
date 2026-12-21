# FPLGaffer Development Log

This document tracks the development history of the FPLGaffer project through distinct development sessions identified from git commit history.

---

## Session 18 
### Monday December 21st 
<br>

**Summary:** This session expanded connected-account functionality with live squad, lineup, transfer, and chip advice, while adding grounded AI commentary, wildcard planning and optimization, and forecast backtesting. It also refactored weekly and wildcard analysis and report history, alongside related documentation, deployment, and UI updates.

**Git Branch:** main <br>
**Git commits:** <br>
0dbec18, fed19b6, f0584da, 742f6cf, c8c514a, 5e84f7d, b259855, 9e95fc2, f3ebd4d, c58d989, e4191e9, c89fcf7, dd94d11, 31954da, 3277048, de70ecf, d6ee839, 0cb2e1f, d84306e, 750f16d, d21ec20, b303205, 1ef6db9, 9d78ac5, 2d5bf5a, a658316 

**Session git history:** 
- Merge pull request #12 from hutchybop/cleanup - *Merged the cleanup and analysis/report history refactor*
- Refactor FPL analysis and report history - *Separated weekly and wildcard analysis, improved report history, and reorganized project files and documentation*
- Merge pull request #11 from hutchybop/wildcard_update - *Merged the live wildcard feature*
- add live wildcard mode update 20261221-1853 - *Added live wildcard recommendations, forecasts, reporting, replay tooling, and tests*
- Merge pull request #10 from hutchybop/auth_upgrade - *Merged connected-account and transfer-analysis upgrades*
- add wildcard report plan 20261221-1107 - *Added wildcard report planning and updated related advice and tests*
- Add grounded live advice and FPL forecast backtest - *Added grounded AI advice and live commentary, plus FPL forecast backtesting and results*
- add auth_plan phase 7 20261218-2148 - *Improved account-related interface styling*
- add auth_plan phase 7 20261218-2121 - *Added chip advice, explanation, reporting, documentation, and tests*
- add auth_plan phase 6 20261218-2108 - *Expanded free and paid transfer advice and reporting*
- add auth_plan phase 5 20261218-2058 - *Implemented lineup analysis, reporting, documentation, and tests*
- add auth_plan phase 4 20261218-2048 - *Added lineup analysis and its report view*
- add auth_plan phase 3 20261218-2041 - *Improved account authentication and token renewal*
- add auth plan phase 2 20261218-2023 - *Added live squad snapshots and account-aware analysis*
- update auth plan 20261218-1145 - *Updated the connected-account implementation plan*
- update to mongodb drop sql 20261218-1137 - *Migrated account persistence from SQL to MongoDB*
- add auth_upgrade phase 1 20261218-1048 - *Introduced Premier League account connection and initial account UI*
- update .gitignore 20261218-1050 - *Ignored additional local and generated files*
- add auth_plan docs 20261218-0917 - *Added the account-upgrade plan, test helper, and implementation issues*
- add ai model to user output 20260901-1726 - *Displayed the selected AI model in user-facing output*
- Fix Opencode API bugs 20260901-1700 - *Fixed AI API integration issues and improved configuration and request handling*
- update ai model 20260831-0917 - *Updated the configured AI model*
- Add wildcard optimizer 20260412-1008 - *Implemented wildcard squad optimization and integrated it into the application*
- Change to zen ai 20260412-0856 - *Switched AI integration and added wildcard response validation*
- Update GW numbering in ui 20260406-1828 - *Improved gameweek numbering in the interface and reports*
- update docs 20260402-2127 - *Updated development and architecture documentation*

---
<br>

## Session 17 
### Thursday April 2nd
<br>

**Summary:** Docker and CI/CD implementation session with production bug fixes including Docker build errors, Node.js deprecation warnings, run analysis errors, and print bugs. Added GitHub Actions workflow and favicon support.

**Git Branch:** main <br>
**Git commits:** <br>
5ba60e3, 016c67b, 9b63d47, ecdf9b0, 85c752e, 7366e7a, 442591a, 14a9ed5, bf267d4, 9ee7067, 63b3503, be7b58b 

**Session git history:** 
- update docker flow - *Updated Docker release workflow for improved CI/CD*
- update docker config - *Updated Docker configuration files*
- Test ship - *Tested Docker image building and shipping*
- Test ship - *Additional Docker shipping tests*
- Add favicon - *Added favicon support to web application*
- Fix run anaylsis bug - *Fixed analysis execution errors*
- Fix Prod print bug - *Resolved production printing issues*
- Fix prod run error - *Fixed production runtime errors*
- Fix docker build error - *Resolved Docker build configuration issues*
- Fix Node.js 24 deprecation warning - *Updated to address Node.js deprecation warnings*
- fix ai bugs, Add Docker + GitHub Actions setup - *Fixed AI-related bugs and added Docker with GitHub Actions*
- update dev log - *Updated development log with session information*

---
<br>

## Session 16 
### Thursday February 19th
<br>

**Summary:** AI prompt and model update session focusing on improving AI recommendations through refined prompt engineering and model configuration updates.

**Git Branch:** prompt <br>
**Git commits:** <br>
261e79a 

**Session git history:** 
- Update ai prompts and model - *Refined AI prompts and updated model configuration for better recommendations*

---
<br>

## Session 15 
### Wednesday February 18th
<br>

**Summary:** Major feature implementation adding a web-based GUI interface using Flask, including base template, custom styling, and multiple page views for the application.

**Git Branch:** gui <br>
**Git commits:** <br>
3c741df 

**Session git history:** 
- add gui - *Added web-based GUI interface with Flask, including base template, styles, and multiple page views*

---
<br>

## Session 14 
### Wednesday February 18th
<br>

**Summary:** Bug fix session addressing minor issues including fixing fixture difficulty multiplier logic to use mode-specific values, correcting cost and points-per-million calculations, adding missing player attribute fields, and resolving variable naming issues in transfer mode.

**Git Branch:** main <br>
**Git commits:** <br>
0c99280 

**Session git history:** 
- update minor bugs - *Fixed fixture difficulty multiplier, cost calculations, player attributes, and variable naming*

---
<br>

## Session 13 
### Saturday November 29th
<br>

**Summary:** Documentation consolidation session focused on removing redundant PROJECT_FLOW.md file and updating development log with proper session-based formatting for improved project documentation structure. 

**Git Branch:** ml_scaling <br>
**Git commits:** <br>
7d92a03 

**Session git history:** 
- update docs - *Removed redundant PROJECT_FLOW.md and updated development log formatting*

---
<br>

## Session 12 
### Saturday November 29th
<br>

**Summary:** Documentation architecture session focused on creating comprehensive project reference materials and updating development guidelines for improved developer onboarding and project maintenance. 

**Git Branch:** ml_scaling <br>
**Git commits:** <br>
*uncommitted changes* 

**Session git history:** 
- Create architecture reference documentation - *Added comprehensive ARCHITECTURE_REFERENCE.md with system overview and dependency mapping*
- Update development log format - *Restored session-based format for better development tracking*
- Update agent guidelines - *Enhanced AGENTS.md with current project commands and structure*
- Update project dependencies - *Modified requirements.txt for current development needs*

---
<br>

## Session 11 
### Friday November 28th
<br>

**Summary:** Final documentation updates to improve agent guidelines and AI error handling warnings for better developer experience. 

**Git Branch:** ml_scaling <br>
**Git commits:** <br>
0e3b221, c4ad80e 

**Session git history:** 
- update Ai error warning - *Improved error messaging for AI API failures*
- Update docs/agents - *Updated agent guidelines with current project information*
---
<br>

## Session 10 
### Monday November 25th
<br>

**Summary:** Code quality improvements with comprehensive function documentation and major documentation reorganization into dedicated docs/ directory for better project structure. 

**Git Branch:** main <br>
**Git commits:** <br>
dedbcad, ad43781, 8adc5a4 

**Session git history:** 
- docs: update development log with session finisher configuration fixes - *Updated development log with latest session information*
- refactor: organize documentation into dedicated docs/ directory - *Moved documentation files to docs/ folder for better organization*
- update function doc strings - *Added comprehensive docstrings to all functions*
---
<br>

## Session 9 
### Monday November 24th
<br>

**Summary:** Code quality improvements by adding black and flake8 linting tools and updating the ML scaler configuration for better rating normalization. 

**Git Branch:** main <br>
**Git commits:** <br>
31559b5 

**Session git history:** 
- update scaler and add black/flake8 checkers - *Added code formatting tools and improved ML scaler configuration*
---
<br>

## Session 8 
### Sunday November 23rd
<br>

**Summary:** Major overhaul of the rating system from simple scoring to machine learning-based normalization with QuantileTransformer, including multiple iterations to fix NaN errors and optimize position-specific ratings. 

**Git Branch:** main <br>
**Git commits:** <br>
0002aa1, 51302f1, a0c84c0, 62709a4, b1f1fa6 

**Session git history:** 
- update ratings for pos - *Adjusted rating calculations for position-specific considerations*
- update ml scaler - *Refined ML scaler configuration for better normalization*
- add new scaler - *Implemented new ML scaling approach using QuantileTransformer*
- fix nan error - *Resolved NaN values in rating calculations*
- change ratings to ml ratings - *Switched from simple scoring to ML-based rating system*
---
<br>

## Session 7 
### Friday November 22nd
<br>

**Summary:** Merge completion and documentation updates to reflect the new restructured project organization and improve user guidance. 

**Git Branch:** main <br>
**Git commits:** <br>
cdeeaa5, 76f4b68, 7346d25 

**Session git history:** 
- update readme.md - *Updated documentation with new project structure*
- update readme.md - *Further readme improvements and clarifications*
- Merge branch 'restructure' into main - *Completed project restructuring merge*
---
<br>

## Session 6 
### Friday November 21st
<br>

**Summary:** Configuration improvements including increasing maximum transfer players to 15 and adding AI model selection capabilities for enhanced user control. 

**Git Branch:** main <br>
**Git commits:** <br>
1534679, 4bf2d74 

**Session git history:** 
- update readme.md and AI_MODEL selection - *Added AI model configuration options*
- change max transfer players to 15 - *Increased transfer analysis limit to full team*
---
<br>

## Session 5 
### Sunday October 31st
<br>

**Summary:** File structure reorganization to improve project modularity and maintainability, likely preparing for future development scaling. 

**Git Branch:** main <br>
**Git commits:** <br>
800825e 

**Session git history:** 
- update file structure - *Reorganized project files for better modularity*
---
<br>

## Session 4 
### Wednesday October 30th
<br>

**Summary:** AI response improvements to enhance the quality and accuracy of transfer and wildcard recommendations provided to users. 

**Git Branch:** main <br>
**Git commits:** <br>
4d8935e 

**Session git history:** 
- impprove AI response - *Enhanced AI response quality and formatting*
---
<br>

## Session 3 
### Wednesday October 15th
<br>

**Summary:** API key management improvements with dual free/paid Groq API key support and documentation updates to reflect new transfer and wildcard mode capabilities. 

**Git Branch:** main <br>
**Git commits:** <br>
8d65b3f, cc6e735, ad14c84, 68ee351 

**Session git history:** 
- add date to outputs - *Added timestamp functionality to report generation*
- update readme.md for new transfer/wildcard modes - *Updated documentation for new features*
- remove unwanted files - *Cleaned up unnecessary project files*
- update to use free & paid Groq API keys - *Implemented dual API key system with fallback*
---
<br>

## Session 2 
### Monday October 13th
<br>

**Summary:** Major feature development session implementing transfer and wildcard modes, AI integration with error handling, and comprehensive documentation updates. 

**Git Branch:** main <br>
**Git commits:** <br>
059444d, 9840692, 1ee9476, 00d8fd1, 3b3c569 

**Session git history:** 
- update readme.md - *Final documentation updates for new features*
- update readme.md - *Updated readme with new mode information*
- update wildcard ai prompt - *Refined AI prompt for wildcard recommendations*
- Add AI error handling - *Implemented robust error handling for AI API calls*
- Add transfer & wildcard modes - *Created core transfer and wildcard analysis modes*
---
<br>

## Session 1 
### Sunday October 12th
<br>

**Summary:** Initial project setup with basic FPLGaffer implementation, TEAM_ID validation, and project configuration including readme and gitignore setup. 

**Git Branch:** main <br>
**Git commits:** <br>
ab05ded, 49ebf4e, f2db513, d8dfe82 

**Session git history:** 
- update .gitignore - *Added appropriate gitignore rules for Python project*
- add TEAM_ID validation - *Implemented team ID validation for security*
- rename readme.md file - *Corrected readme file naming*
- initial FPLGaffer commit - *Created initial project structure and basic functionality*
---
<br>
