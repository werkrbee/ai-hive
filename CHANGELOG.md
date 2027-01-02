# Changelog

## [0.38.0](https://github.com/werkrbee/ai-hive/compare/v0.37.0...v0.38.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **agents-hive:** a team and a passport with an eval must have approval, and a quality evaluation must have identity. docs/product-adoption.md has the upgrade steps.

### Features

* **agents-hive:** hold promotion on recorded drift until a logged answer ([#567](https://github.com/werkrbee/ai-hive/issues/567)) ([9411490](https://github.com/werkrbee/ai-hive/commit/9411490c9d83bafaafe7cf777ddd2ea751f5d2ca)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563)
* **agents-hive:** keep what the provider said about each model call ([#576](https://github.com/werkrbee/ai-hive/issues/576)) ([336cfb2](https://github.com/werkrbee/ai-hive/commit/336cfb20c8d818085fad33f24726f083fff98e6b))
* **agents-hive:** only named approvers can answer for a team, drift or quality use ([#568](https://github.com/werkrbee/ai-hive/issues/568)) ([ae0bf78](https://github.com/werkrbee/ai-hive/commit/ae0bf78cae31c277fdca3c52d78b0c6792a520d7)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563)
* **knowledge-hive:** accept refused and verified answers in the audit log ([#566](https://github.com/werkrbee/ai-hive/issues/566)) ([cccac40](https://github.com/werkrbee/ai-hive/commit/cccac400f64da0896d2c3a86f798cfb8c250cb55)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563)
* **workflows-hive:** cover contracts and every policy in a team's approval ([#598](https://github.com/werkrbee/ai-hive/issues/598)) ([1132f53](https://github.com/werkrbee/ai-hive/commit/1132f53ac17be0f7d22441478484a7a064e1b4e2)), refs [#413](https://github.com/werkrbee/ai-hive/issues/413)
* **workflows-hive:** sign answers with a security key, and verify them at each use ([#572](https://github.com/werkrbee/ai-hive/issues/572)) ([bc217f5](https://github.com/werkrbee/ai-hive/commit/bc217f5d40810b372818f6e4192abe05d5938842)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563)
* **workflows-hive:** stop before the next call when the approved team changes ([#595](https://github.com/werkrbee/ai-hive/issues/595)) ([13243b5](https://github.com/werkrbee/ai-hive/commit/13243b5b203378dfe473bc204d300565accff3d8)), refs [#413](https://github.com/werkrbee/ai-hive/issues/413) [#414](https://github.com/werkrbee/ai-hive/issues/414) [#448](https://github.com/werkrbee/ai-hive/issues/448)


### Bug fixes

* **agents-hive:** close the gaps the review of named approvers found ([#569](https://github.com/werkrbee/ai-hive/issues/569)) ([fb35adf](https://github.com/werkrbee/ai-hive/commit/fb35adf561f428ed62a955fdad5bfa4873b01321)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563)
* **agents-hive:** pin everything the quality judge depends on ([#591](https://github.com/werkrbee/ai-hive/issues/591)) ([d832813](https://github.com/werkrbee/ai-hive/commit/d8328133ad3fec654ead63675fcb9462e85a0499)), refs [#447](https://github.com/werkrbee/ai-hive/issues/447) [#414](https://github.com/werkrbee/ai-hive/issues/414) [#448](https://github.com/werkrbee/ai-hive/issues/448)
* **agents-hive:** read team members' passports from the engine's folder, and pin same-second answer order ([#564](https://github.com/werkrbee/ai-hive/issues/564)) ([785d40d](https://github.com/werkrbee/ai-hive/commit/785d40dbf066e8c7f638014d0601cdc34eb73120))
* don't blame a queue file for a failed audit write, and keep the A2A sweep going past one bad run ([#561](https://github.com/werkrbee/ai-hive/issues/561)) ([72bcc20](https://github.com/werkrbee/ai-hive/commit/72bcc209984c33c68582f2ab6808fcba11076ede)), refs [#560](https://github.com/werkrbee/ai-hive/issues/560)
* **plugins-hive:** hold a package use on a request the audit log doesn't name ([#582](https://github.com/werkrbee/ai-hive/issues/582)) ([4c471fb](https://github.com/werkrbee/ai-hive/commit/4c471fbc9ff65c16d935b42b84c684d13dac42a8)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* record the model prices that changed or came due at the new year ([#599](https://github.com/werkrbee/ai-hive/issues/599)) ([7b99fa0](https://github.com/werkrbee/ai-hive/commit/7b99fa008cd151904aa3319711cc8804e79ce219)), refs [#575](https://github.com/werkrbee/ai-hive/issues/575)
* **workflows-hive:** catch more edits to a queue item, and say what works when one is refused ([#578](https://github.com/werkrbee/ai-hive/issues/578)) ([ad7242d](https://github.com/werkrbee/ai-hive/commit/ad7242dc338dd191315ecda0d4fe33dfbf07a206)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** check approval text against its run, and read odd queue files safely ([#580](https://github.com/werkrbee/ai-hive/issues/580)) ([d81b3d6](https://github.com/werkrbee/ai-hive/commit/d81b3d68416fbe25046c0db96cb3cab1f15a24ea)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** give safe advice for a queue item, and act only on the run it names ([#579](https://github.com/werkrbee/ai-hive/issues/579)) ([eccc017](https://github.com/werkrbee/ai-hive/commit/eccc017ce8114afcc6705263aee40f13fbb47bd8)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** hold a run started under a passport to its budget ([#600](https://github.com/werkrbee/ai-hive/issues/600)) ([6de43ef](https://github.com/werkrbee/ai-hive/commit/6de43ef8681786d89cc04e8d3880b1e89a5add86)), refs [#413](https://github.com/werkrbee/ai-hive/issues/413)
* **workflows-hive:** hold every queue reader to the item its file is named for ([#581](https://github.com/werkrbee/ai-hive/issues/581)) ([81b258e](https://github.com/werkrbee/ai-hive/commit/81b258e240ee8a1fd56f10afdfc5108518e16ce2)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** keep a failed helper's unknown cost reserved ([#596](https://github.com/werkrbee/ai-hive/issues/596)) ([951fe97](https://github.com/werkrbee/ai-hive/commit/951fe9760cc0f8bc45e03224d958feff9e7e8aa4)), refs [#592](https://github.com/werkrbee/ai-hive/issues/592) [#570](https://github.com/werkrbee/ai-hive/issues/570) [#492](https://github.com/werkrbee/ai-hive/issues/492)
* **workflows-hive:** keep queue items in step with their runs ([#583](https://github.com/werkrbee/ai-hive/issues/583)) ([7e770bd](https://github.com/werkrbee/ai-hive/commit/7e770bdee885b48c65fb0e191c8330d7366740fb)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** keep who cancelled a run on its queue item ([#585](https://github.com/werkrbee/ai-hive/issues/585)) ([30395c8](https://github.com/werkrbee/ai-hive/commit/30395c8120c7aa279b09985a32b15a4911e2fdd4)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** refuse unusable costs and turns under a changed passport ([#602](https://github.com/werkrbee/ai-hive/issues/602)) ([77d7f01](https://github.com/werkrbee/ai-hive/commit/77d7f01c2eb0caff0636945821b6753a3316d012)), refs [#413](https://github.com/werkrbee/ai-hive/issues/413)
* **workflows-hive:** settle a queue item only by an answer that is its own ([#586](https://github.com/werkrbee/ai-hive/issues/586)) ([3bbda26](https://github.com/werkrbee/ai-hive/commit/3bbda26d650ec59681f43efe4d02c77456f557fe)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563) [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** stop counting a wait after a crash as working time ([#597](https://github.com/werkrbee/ai-hive/issues/597)) ([e9b69bf](https://github.com/werkrbee/ai-hive/commit/e9b69bf409f9aaa8358423639cf3e9e3088ee492)), refs [#570](https://github.com/werkrbee/ai-hive/issues/570)
* **workflows-hive:** take no answer to an edited item, and sign only by its whole ID ([#573](https://github.com/werkrbee/ai-hive/issues/573)) ([a932b5c](https://github.com/werkrbee/ai-hive/commit/a932b5c4dfbc6e8f432a904065405b2c33273c92)), refs [#448](https://github.com/werkrbee/ai-hive/issues/448) [#563](https://github.com/werkrbee/ai-hive/issues/563)


### Documentation

* **agents-hive:** design named and verified approvers and a protected evaluator ([#565](https://github.com/werkrbee/ai-hive/issues/565)) ([dd13822](https://github.com/werkrbee/ai-hive/commit/dd138228a233f6c8f09592b2d4a5679eeee1f82a))
* draft AI spend accounting, forecast and privacy contracts, and a harness reporting map ([#574](https://github.com/werkrbee/ai-hive/issues/574)) ([b999597](https://github.com/werkrbee/ai-hive/commit/b9995975a6702b05b957295234ddb00d0f92f5da))

## [0.37.0](https://github.com/werkrbee/ai-hive/compare/v0.36.0...v0.37.0) (2026-12-21)


### Features

* **workflows-hive:** mark a package request revoked after it was queued ([#557](https://github.com/werkrbee/ai-hive/issues/557)) ([bd60e2a](https://github.com/werkrbee/ai-hive/commit/bd60e2a0cfbdc7ab1b24bf0cd2d10f683490941c)), refs [#542](https://github.com/werkrbee/ai-hive/issues/542)


### Bug fixes

* **workflows-hive:** direct an item with a stale status and drop "only" from the fix-in-place advice ([#553](https://github.com/werkrbee/ai-hive/issues/553)) ([214754f](https://github.com/werkrbee/ai-hive/commit/214754f2e94f55fb628b7c588a6ee321d7603daf)), refs [#551](https://github.com/werkrbee/ai-hive/issues/551)
* **workflows-hive:** don't over-warn on a revoked configuration, escape log values, and harden stale-status edges ([#559](https://github.com/werkrbee/ai-hive/issues/559)) ([7fa0120](https://github.com/werkrbee/ai-hive/commit/7fa012060de7ccb239a6cb78e16fdcd7a7937b42)), refs [#558](https://github.com/werkrbee/ai-hive/issues/558)

## [0.36.0](https://github.com/werkrbee/ai-hive/compare/v0.35.0...v0.36.0) (2026-12-20)


### Features

* **mcp-hive:** record why filesystem and git don't carry in a package ([#534](https://github.com/werkrbee/ai-hive/issues/534)) ([5743dce](https://github.com/werkrbee/ai-hive/commit/5743dce4b52a0e568723a6de1062805b34cee6a0)), refs [#463](https://github.com/werkrbee/ai-hive/issues/463) [#424](https://github.com/werkrbee/ai-hive/issues/424)
* **plugins-hive:** record the MCP transports Codex and Grok Build document for plugins ([#536](https://github.com/werkrbee/ai-hive/issues/536)) ([f7097b4](https://github.com/werkrbee/ai-hive/commit/f7097b49ed03db2e43d27a26b0a135406e0c179e)), refs [#464](https://github.com/werkrbee/ai-hive/issues/464) [#424](https://github.com/werkrbee/ai-hive/issues/424)
* **workflows-hive:** mark a revoked package request in the review queue's list ([#541](https://github.com/werkrbee/ai-hive/issues/541)) ([da42c96](https://github.com/werkrbee/ai-hive/commit/da42c968f520b147da4bc0614659c65311591a51)), refs [#517](https://github.com/werkrbee/ai-hive/issues/517) [#472](https://github.com/werkrbee/ai-hive/issues/472)


### Bug fixes

* **workflows-hive:** don't crash review_queue list on a package item with present null ([#544](https://github.com/werkrbee/ai-hive/issues/544)) ([5122b33](https://github.com/werkrbee/ai-hive/commit/5122b33779f99669308f39d70bd4b28d3801eb3b)), refs [#543](https://github.com/werkrbee/ai-hive/issues/543)
* **workflows-hive:** don't read a broken status as a settled approval, and refine the malformed-item advice ([#550](https://github.com/werkrbee/ai-hive/issues/550)) ([4ffcc3f](https://github.com/werkrbee/ai-hive/commit/4ffcc3fe8a5f907ad9c045f7c0d5d75d91f0bbaf)), refs [#549](https://github.com/werkrbee/ai-hive/issues/549)
* **workflows-hive:** give kind-specific advice for a malformed or unreadable queue item ([#548](https://github.com/werkrbee/ai-hive/issues/548)) ([b262fcb](https://github.com/werkrbee/ai-hive/commit/b262fcbd37035b474926257539c48b8bf09075d9)), refs [#547](https://github.com/werkrbee/ai-hive/issues/547)
* **workflows-hive:** keep one corrupt queue file from hiding the queue or ending the MCP server ([#546](https://github.com/werkrbee/ai-hive/issues/546)) ([e7f87b3](https://github.com/werkrbee/ai-hive/commit/e7f87b371d7251b5cfd3a6b2d7c428097d2f7019)), refs [#545](https://github.com/werkrbee/ai-hive/issues/545)


### CI

* bump actions/checkout from 6.1.0 to 7.0.1 ([#540](https://github.com/werkrbee/ai-hive/issues/540)) ([3139096](https://github.com/werkrbee/ai-hive/commit/31390963fc2ee09d170a4213e67e156055ceb729))
* bump actions/setup-python from 6.3.0 to 7.1.0 ([#539](https://github.com/werkrbee/ai-hive/issues/539)) ([894aa72](https://github.com/werkrbee/ai-hive/commit/894aa72c33b5988d903332a3a2c79f10d3abcf75))
* bump googleapis/release-please-action from 5.0.2 to 5.0.3 ([#538](https://github.com/werkrbee/ai-hive/issues/538)) ([dc12921](https://github.com/werkrbee/ai-hive/commit/dc1292169e3cd652159b232318387b3500780bf9))
* let Dependabot propose updates to the SHA-pinned GitHub Actions ([#537](https://github.com/werkrbee/ai-hive/issues/537)) ([7a9b472](https://github.com/werkrbee/ai-hive/commit/7a9b47238e2f30c0f229fd92d04035b2db08f5d8)), refs [#514](https://github.com/werkrbee/ai-hive/issues/514)

## [0.35.0](https://github.com/werkrbee/ai-hive/compare/v0.34.0...v0.35.0) (2026-12-15)


### ⚠ BREAKING CHANGES

* **plugins-hive:** plugins-hive's install.py and projects-hive's init.py take --harness instead of --target to name an approval, and package_approval.install_holds takes a harness.

### Features

* **plugins-hive:** approve an install per harness by what its native files enforce ([#531](https://github.com/werkrbee/ai-hive/issues/531)) ([64637cc](https://github.com/werkrbee/ai-hive/commit/64637ccaf545d8eb13b16c906014e59c115e1b01)), closes [#528](https://github.com/werkrbee/ai-hive/issues/528)
* **projects-hive:** show a scaffold's pack plan and test it installs only into the project ([#532](https://github.com/werkrbee/ai-hive/issues/532)) ([15f30c4](https://github.com/werkrbee/ai-hive/commit/15f30c4552b150610347b83fd47ec32e4530b93c)), closes [#455](https://github.com/werkrbee/ai-hive/issues/455) [#423](https://github.com/werkrbee/ai-hive/issues/423)


### Bug fixes

* **skills-hive:** quote barry's and patricia's metadata so they pass Agent Skills ([#527](https://github.com/werkrbee/ai-hive/issues/527)) ([7c2ee32](https://github.com/werkrbee/ai-hive/commit/7c2ee32c23d5f88076049c749b98751471d36b71))


### Documentation

* **plugins-hive:** decide how a pack's controls reach a product ([#528](https://github.com/werkrbee/ai-hive/issues/528)) ([#530](https://github.com/werkrbee/ai-hive/issues/530)) ([b3900e3](https://github.com/werkrbee/ai-hive/commit/b3900e3ab54aecf2d1bf3de34b6fd3ac4ef95d94))

## [0.34.0](https://github.com/werkrbee/ai-hive/compare/v0.33.0...v0.34.0) (2026-12-14)


### ⚠ BREAKING CHANGES

* **plugins-hive,projects-hive:** a no-scope install that writes into a project now needs an approval named with --target, --use and --audience.

### Bug fixes

* **plugins-hive,projects-hive:** hold a no-scope install into a project like project scope ([#525](https://github.com/werkrbee/ai-hive/issues/525)) ([1736b0c](https://github.com/werkrbee/ai-hive/commit/1736b0c76741b608923c0a01321a078759d66211)), closes [#478](https://github.com/werkrbee/ai-hive/issues/478) [#455](https://github.com/werkrbee/ai-hive/issues/455)

## [0.33.0](https://github.com/werkrbee/ai-hive/compare/v0.32.0...v0.33.0) (2026-12-14)


### Features

* **agents-hive,knowledge-hive:** back team and quality answers with the audit log ([#518](https://github.com/werkrbee/ai-hive/issues/518)) ([8ae6675](https://github.com/werkrbee/ai-hive/commit/8ae6675614c9f045281ab391f66a46a1b341b657))
* **knowledge-hive,workflows-hive:** anchor team and quality audit entries ([#521](https://github.com/werkrbee/ai-hive/issues/521)) ([252d339](https://github.com/werkrbee/ai-hive/commit/252d33977041ddf021289b099cb1d5e9bf10fcfd))


### Bug fixes

* **plugins-hive:** say a revoked configuration stays revoked, and warn before asking again ([#516](https://github.com/werkrbee/ai-hive/issues/516)) ([18d90cd](https://github.com/werkrbee/ai-hive/commit/18d90cd89607c142fe2a71626149793ce3ee0a78)), closes [#472](https://github.com/werkrbee/ai-hive/issues/472)


### Refactoring

* **knowledge-hive,workflows-hive:** refuse approval entries in the plain audit append ([#524](https://github.com/werkrbee/ai-hive/issues/524)) ([b226874](https://github.com/werkrbee/ai-hive/commit/b2268743e2a142b2230b33e06689bfa44090fc0a)), closes [#522](https://github.com/werkrbee/ai-hive/issues/522)


### Documentation

* **plugins-hive,agents-hive,knowledge-hive:** document recovering from an edited or missing queue item ([#523](https://github.com/werkrbee/ai-hive/issues/523)) ([deb02af](https://github.com/werkrbee/ai-hive/commit/deb02afdb6bcb882f7e39670cbf790714d3fc2b1))


### CI

* run release-please-action v5.0.2 on Node.js 24, pinned by SHA ([#512](https://github.com/werkrbee/ai-hive/issues/512)) ([d6cdca1](https://github.com/werkrbee/ai-hive/commit/d6cdca1658433ff497caa6a6760bcfc0d79e675b)), closes [#511](https://github.com/werkrbee/ai-hive/issues/511)

## [0.32.0](https://github.com/werkrbee/ai-hive/compare/v0.31.0...v0.32.0) (2026-12-12)


### Features

* **plugins-hive:** hold shared-scope installs on package approval ([#477](https://github.com/werkrbee/ai-hive/issues/477)) ([fddf092](https://github.com/werkrbee/ai-hive/commit/fddf0921d00ea3dc74bb2e68249cf0f71e6ee6da))


### Bug fixes

* **agents-hive:** take the latest team and quality request from the audit log, not createdAt order ([#496](https://github.com/werkrbee/ai-hive/issues/496)) ([16821f5](https://github.com/werkrbee/ai-hive/commit/16821f57d1fc67373722a24e47f043dfe3650f88))
* **harnesses:** keep the former cursor id working and show Grok Build's mentions ([#510](https://github.com/werkrbee/ai-hive/issues/510)) ([e4d90e0](https://github.com/werkrbee/ai-hive/commit/e4d90e085fd273f882b4084dc8fd23e17747516e)), closes [#475](https://github.com/werkrbee/ai-hive/issues/475)
* **knowledge-hive,plugins-hive:** require an opaque ID for a package's audience ([#481](https://github.com/werkrbee/ai-hive/issues/481)) ([0e7cd41](https://github.com/werkrbee/ai-hive/commit/0e7cd416559ba8444e2da4a8a14f64edf85608de))
* **plugins-hive:** anchor package entries so a log cut short is caught ([#485](https://github.com/werkrbee/ai-hive/issues/485)) ([d42da80](https://github.com/werkrbee/ai-hive/commit/d42da8044f9643aa34e59c811cbb814f2ec370a0))
* **plugins-hive:** check package revocations against the audit log ([#482](https://github.com/werkrbee/ai-hive/issues/482)) ([15c72f7](https://github.com/werkrbee/ai-hive/commit/15c72f751357ed14015c8c12a91c57e6b667805e))
* **plugins-hive:** take the latest package request from the audit log, not createdAt order ([#493](https://github.com/werkrbee/ai-hive/issues/493)) ([c6c728e](https://github.com/werkrbee/ai-hive/commit/c6c728e7548d2b7f30f744725452212ee41c1505))
* **plugins-hive:** write the revocation record before its audit entry ([#473](https://github.com/werkrbee/ai-hive/issues/473)) ([baf53fb](https://github.com/werkrbee/ai-hive/commit/baf53fb9dee47a3aaad7b073cca52500fb5898da)), closes [#471](https://github.com/werkrbee/ai-hive/issues/471)
* **skills-hive:** install global Grok Build skills where the Terminal UI reads them ([#504](https://github.com/werkrbee/ai-hive/issues/504)) ([c31fe7b](https://github.com/werkrbee/ai-hive/commit/c31fe7b220b8462bd2573e2f0d4e3267d3263701))
* **workflows-hive:** keep both items when the same request comes twice in one second ([#489](https://github.com/werkrbee/ai-hive/issues/489)) ([2c09caf](https://github.com/werkrbee/ai-hive/commit/2c09caf4fa32839dd1325847337e5a6d9a358959))


### Refactoring

* rename Cursor to Grok Build ([#501](https://github.com/werkrbee/ai-hive/issues/501)) ([ab1b11f](https://github.com/werkrbee/ai-hive/commit/ab1b11fd96b787ab3080add7dd2575f4e1f2dc92))
* **skills-hive:** rename Cursor to Grok Build in Barry's skill, with a v8 baseline ([#508](https://github.com/werkrbee/ai-hive/issues/508)) ([afb5523](https://github.com/werkrbee/ai-hive/commit/afb5523853ea370b10d8da1e90c488808a077984))


### Documentation

* **plugins-hive:** explain recovery when the audit log fails its check ([#487](https://github.com/werkrbee/ai-hive/issues/487)) ([256c1da](https://github.com/werkrbee/ai-hive/commit/256c1da3bbe45cb047bd95318657cc7234e1e611))
* **skills-hive:** note the Grok Build install move and refresh its skills profile ([#506](https://github.com/werkrbee/ai-hive/issues/506)) ([ae6cc5e](https://github.com/werkrbee/ai-hive/commit/ae6cc5ea39eddace0ed7b94eabc352455b17edf5))

## [0.31.0](https://github.com/werkrbee/ai-hive/compare/v0.30.0...v0.31.0) (2026-12-07)


### Features

* **plugins-hive:** approve a specific package for specific people ([#466](https://github.com/werkrbee/ai-hive/issues/466)) ([6abfbb2](https://github.com/werkrbee/ai-hive/commit/6abfbb204b23c31044cd52c79a2ae0ded9c97936))

## [0.30.0](https://github.com/werkrbee/ai-hive/compare/v0.29.0...v0.30.0) (2026-12-07)


### Features

* **plugins-hive:** export a pack as an Agent Plugins package with a support report ([#460](https://github.com/werkrbee/ai-hive/issues/460)) ([4891e31](https://github.com/werkrbee/ai-hive/commit/4891e3142b4a4a29d2c939f5a4315e7a5212a01c)), closes [#424](https://github.com/werkrbee/ai-hive/issues/424)

## [0.29.0](https://github.com/werkrbee/ai-hive/compare/v0.28.0...v0.29.0) (2026-12-07)


### Features

* **plugins-hive:** plan where a pack installs before writing anything ([#454](https://github.com/werkrbee/ai-hive/issues/454)) ([34f44f3](https://github.com/werkrbee/ai-hive/commit/34f44f32e9c3eba75c47f7d884b74eb73c8a2c9b)), closes [#423](https://github.com/werkrbee/ai-hive/issues/423)

## [0.28.0](https://github.com/werkrbee/ai-hive/compare/v0.27.0...v0.28.0) (2026-12-06)


### Features

* **plugins-hive:** check every pack against a schema before installing it ([#451](https://github.com/werkrbee/ai-hive/issues/451)) ([0716866](https://github.com/werkrbee/ai-hive/commit/071686680e381de0a809e77139a1e988f7043728)), closes [#419](https://github.com/werkrbee/ai-hive/issues/419)

## [0.27.0](https://github.com/werkrbee/ai-hive/compare/v0.26.0...v0.27.0) (2026-12-05)


### Features

* **skills-hive:** give each reviewed skill an owner card ([#440](https://github.com/werkrbee/ai-hive/issues/440)) ([61485f0](https://github.com/werkrbee/ai-hive/commit/61485f0a27a42f92345e7d32d370d90b2e8bc8a1)), closes [#422](https://github.com/werkrbee/ai-hive/issues/422)

## [0.26.0](https://github.com/werkrbee/ai-hive/compare/v0.25.0...v0.26.0) (2026-12-05)


### Features

* **agents-hive:** judge useful work with no one right answer ([#435](https://github.com/werkrbee/ai-hive/issues/435)) ([11292e1](https://github.com/werkrbee/ai-hive/commit/11292e156e75f546842b9aa953097d6e76243aaa)), closes [#414](https://github.com/werkrbee/ai-hive/issues/414)

## [0.25.0](https://github.com/werkrbee/ai-hive/compare/v0.24.0...v0.25.0) (2026-12-04)


### Features

* **agents-hive:** check the whole agent team before putting it to work ([#433](https://github.com/werkrbee/ai-hive/issues/433)) ([5746cc5](https://github.com/werkrbee/ai-hive/commit/5746cc5169101857e6490a750c2471d3868a3b71)), closes [#413](https://github.com/werkrbee/ai-hive/issues/413)

## [0.24.0](https://github.com/werkrbee/ai-hive/compare/v0.23.0...v0.24.0) (2026-12-04)


### Features

* **workflows-hive:** stop a job and every helper working on it ([#427](https://github.com/werkrbee/ai-hive/issues/427)) ([790ee08](https://github.com/werkrbee/ai-hive/commit/790ee084fb56d534d970516a7176648aad870366)), closes [#412](https://github.com/werkrbee/ai-hive/issues/412)

## [0.23.0](https://github.com/werkrbee/ai-hive/compare/v0.22.0...v0.23.0) (2026-12-04)


### Features

* **rules-hive:** add an opt-in native platform design consistency standard ([#39](https://github.com/werkrbee/ai-hive/issues/39)) ([a2d8666](https://github.com/werkrbee/ai-hive/commit/a2d866671e33c5d1effbdff3f6eb12ea9a173459)), closes [#38](https://github.com/werkrbee/ai-hive/issues/38)


### Documentation

* **agents-hive:** say what hosted Barry's prompt holds and leaves out ([#421](https://github.com/werkrbee/ai-hive/issues/421)) ([425074c](https://github.com/werkrbee/ai-hive/commit/425074c730e757895c112fff949e269c87d05d55)), closes [#52](https://github.com/werkrbee/ai-hive/issues/52)
* mark the frontier ecosystem gaps done in the P2.2 plan ([#166](https://github.com/werkrbee/ai-hive/issues/166)) ([c241d81](https://github.com/werkrbee/ai-hive/commit/c241d81bedb55862cf35ab6aca74d3a9d9456e01))
* monthly open-weight model license and download review ([#403](https://github.com/werkrbee/ai-hive/issues/403)) ([eddb6a0](https://github.com/werkrbee/ai-hive/commit/eddb6a006b86ef50fafb9c52e56388b1f13fe56a))

## [0.22.0](https://github.com/werkrbee/ai-hive/compare/v0.21.0...v0.22.0) (2026-12-03)


### Features

* **skills-hive:** discover customer outcomes before planning ([#53](https://github.com/werkrbee/ai-hive/issues/53)) ([e66af3d](https://github.com/werkrbee/ai-hive/commit/e66af3d33741a3b4757531c8a28204f7e2280272)), closes [#52](https://github.com/werkrbee/ai-hive/issues/52)

## [0.21.0](https://github.com/werkrbee/ai-hive/compare/v0.20.0...v0.21.0) (2026-12-03)


### Features

* **plugins-hive:** let a pack install workflows-hive and knowledge-hive ([#409](https://github.com/werkrbee/ai-hive/issues/409)) ([831eb6a](https://github.com/werkrbee/ai-hive/commit/831eb6af0137abec73227f30f8e71df6c5b49e32)), closes [#66](https://github.com/werkrbee/ai-hive/issues/66)

## [0.20.0](https://github.com/werkrbee/ai-hive/compare/v0.19.0...v0.20.0) (2026-12-03)


### Features

* **rules-hive, agents-hive:** let the policy and contract checkers check a product's files ([#407](https://github.com/werkrbee/ai-hive/issues/407)) ([6c0f93b](https://github.com/werkrbee/ai-hive/commit/6c0f93bb4f54d124fb3dd410b55bff4c72c5fd57)), closes [#65](https://github.com/werkrbee/ai-hive/issues/65)

## [0.19.0](https://github.com/werkrbee/ai-hive/compare/v0.18.0...v0.19.0) (2026-12-03)


### Features

* **workflows-hive:** enforce a delegate's seconds as working time ([#404](https://github.com/werkrbee/ai-hive/issues/404)) ([81322c4](https://github.com/werkrbee/ai-hive/commit/81322c4922c8ad591a58504549b8f11339ec1c77))


### Documentation

* **agents-hive:** record hosted Patricia's first month under the assurance loop ([#406](https://github.com/werkrbee/ai-hive/issues/406)) ([62bb12f](https://github.com/werkrbee/ai-hive/commit/62bb12fcf2df8135c4575d95c04a6b32e1eac9d1)), closes [#133](https://github.com/werkrbee/ai-hive/issues/133) [#122](https://github.com/werkrbee/ai-hive/issues/122)

## [0.18.0](https://github.com/werkrbee/ai-hive/compare/v0.17.0...v0.18.0) (2026-12-02)


### Features

* **agents-hive:** propose eval cases from review decisions ([#400](https://github.com/werkrbee/ai-hive/issues/400)) ([bad1ae2](https://github.com/werkrbee/ai-hive/commit/bad1ae2319b169c1ee8237cfc56d12c01ee2b912)), closes [#146](https://github.com/werkrbee/ai-hive/issues/146) [#140](https://github.com/werkrbee/ai-hive/issues/140)
* **knowledge-hive, agents-hive:** keep an agent's lessons when its model changes ([#402](https://github.com/werkrbee/ai-hive/issues/402)) ([a460070](https://github.com/werkrbee/ai-hive/commit/a46007043db7d20e78400c1ebc7f65a7c6e588fb))
* **workflows-hive:** steer a paused run with direction ([#398](https://github.com/werkrbee/ai-hive/issues/398)) ([788c453](https://github.com/werkrbee/ai-hive/commit/788c4535d0cc70972f388b501c90bd1239c85e1d)), closes [#145](https://github.com/werkrbee/ai-hive/issues/145) [#140](https://github.com/werkrbee/ai-hive/issues/140)


### Bug fixes

* **agents-hive, workflows-hive:** address review notes on steering and proposed cases ([#401](https://github.com/werkrbee/ai-hive/issues/401)) ([262b2ca](https://github.com/werkrbee/ai-hive/commit/262b2ca1b43aaa5dd505d19900bf8f291c797b0d))

## [0.17.0](https://github.com/werkrbee/ai-hive/compare/v0.16.0...v0.17.0) (2026-12-01)


### Features

* **agents-hive:** list every agent with its owner, version, spend and eval status ([#389](https://github.com/werkrbee/ai-hive/issues/389)) ([e4db84d](https://github.com/werkrbee/ai-hive/commit/e4db84d9b1ceef404604f88d2a74cf9465976955))
* **knowledge-hive:** report cost per accepted outcome ([#397](https://github.com/werkrbee/ai-hive/issues/397)) ([5713dd4](https://github.com/werkrbee/ai-hive/commit/5713dd42079dd50361e90b73574607905fda4bc3))
* name the passport a ledger entry was spent under ([#391](https://github.com/werkrbee/ai-hive/issues/391)) ([6b27eec](https://github.com/werkrbee/ai-hive/commit/6b27eec721da9d603b8e10ab8baa29578c22fe63))
* **observability-hive:** add bounded local and OTLP signal export ([#388](https://github.com/werkrbee/ai-hive/issues/388)) ([9eeb257](https://github.com/werkrbee/ai-hive/commit/9eeb257daeb319e55c11c978c1e873d11c432993)), closes [#376](https://github.com/werkrbee/ai-hive/issues/376) [#371](https://github.com/werkrbee/ai-hive/issues/371) [#369](https://github.com/werkrbee/ai-hive/issues/369)
* **observability-hive:** correlate evaluation drift with runtime and change evidence ([#395](https://github.com/werkrbee/ai-hive/issues/395)) ([0d7e810](https://github.com/werkrbee/ai-hive/commit/0d7e810b3926215805351eb4cb5b3f8e18f87468))
* **observability-hive:** define correlated signal and privacy contracts ([#386](https://github.com/werkrbee/ai-hive/issues/386)) ([05c6ffa](https://github.com/werkrbee/ai-hive/commit/05c6ffa7fc8c1eaab8e7fffbd3762bfb3249cce4))
* **observability-hive:** project agent ownership and lifecycle evidence ([#392](https://github.com/werkrbee/ai-hive/issues/392)) ([1303888](https://github.com/werkrbee/ai-hive/commit/13038888bfb5fc55cd0b1e3953b86e3ad52d3d93))
* **observability-hive:** report health, performance and quality with SLO evidence ([#393](https://github.com/werkrbee/ai-hive/issues/393)) ([6b5fb18](https://github.com/werkrbee/ai-hive/commit/6b5fb186caf8fb75776a001a61829265393fa609))
* **observability-hive:** surface security warning evidence and escalation routes ([#394](https://github.com/werkrbee/ai-hive/issues/394)) ([76d5b19](https://github.com/werkrbee/ai-hive/commit/76d5b19cd9ff540cd28e0ebd3c1cc1db36c8eac9))
* trace runs and model calls with OpenTelemetry ([#387](https://github.com/werkrbee/ai-hive/issues/387)) ([ca291db](https://github.com/werkrbee/ai-hive/commit/ca291db0ebac5a5741bdd8030b9eb1e888e55ed3)), closes [#144](https://github.com/werkrbee/ai-hive/issues/144) [#140](https://github.com/werkrbee/ai-hive/issues/140) [#371](https://github.com/werkrbee/ai-hive/issues/371) [#369](https://github.com/werkrbee/ai-hive/issues/369)


### Bug fixes

* record Gemini 4 Argon's price now its launch price has ended ([#396](https://github.com/werkrbee/ai-hive/issues/396)) ([6f0e6c9](https://github.com/werkrbee/ai-hive/commit/6f0e6c97262efd633cb651cc2449aa20eca39e3f)), closes [#368](https://github.com/werkrbee/ai-hive/issues/368)


### Documentation

* **claude:** list only the files a release changes in /release ([#366](https://github.com/werkrbee/ai-hive/issues/366)) ([7c8e2cf](https://github.com/werkrbee/ai-hive/commit/7c8e2cf576d25be2de2f5439691a9713e394fcb0))
* decide the observability-hive boundary and delivery architecture ([#385](https://github.com/werkrbee/ai-hive/issues/385)) ([bc71c0e](https://github.com/werkrbee/ai-hive/commit/bc71c0e33e3346d820527c663608bda58bf22862)), closes [#374](https://github.com/werkrbee/ai-hive/issues/374) [#370](https://github.com/werkrbee/ai-hive/issues/370) [#369](https://github.com/werkrbee/ai-hive/issues/369)

## [0.16.0](https://github.com/werkrbee/ai-hive/compare/v0.15.1...v0.16.0) (2026-11-24)


### Features

* **harnesses:** align Copilot Studio, verify its row and record its call of Patricia ([#365](https://github.com/werkrbee/ai-hive/issues/365)) ([4ae98a2](https://github.com/werkrbee/ai-hive/commit/4ae98a23fbbecd145f34ca90ca1d998dd89824f9))
* **harnesses:** record Copilot Studio's call of Patricia and verify its row ([4ae98a2](https://github.com/werkrbee/ai-hive/commit/4ae98a23fbbecd145f34ca90ca1d998dd89824f9)), closes [#245](https://github.com/werkrbee/ai-hive/issues/245) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* **harnesses:** verify Copilot Studio's row and write its guide ([4ae98a2](https://github.com/werkrbee/ai-hive/commit/4ae98a23fbbecd145f34ca90ca1d998dd89824f9))


### Bug fixes

* **a2a:** serve an MCP request without a version header after initialize ([#363](https://github.com/werkrbee/ai-hive/issues/363)) ([8c61f13](https://github.com/werkrbee/ai-hive/commit/8c61f13d699f35f813ffaac9e77af9ad8bbd8b91)), closes [#245](https://github.com/werkrbee/ai-hive/issues/245)

## [0.15.1](https://github.com/werkrbee/ai-hive/compare/v0.15.0...v0.15.1) (2026-11-21)


### Bug fixes

* **skills-hive:** place Autopilot, formerly Scout, in Microsoft 365 Copilot ([#358](https://github.com/werkrbee/ai-hive/issues/358)) ([f02975e](https://github.com/werkrbee/ai-hive/commit/f02975eea8223057a6bdd897ee5b166822e2bdb8)), closes [#261](https://github.com/werkrbee/ai-hive/issues/261) [#229](https://github.com/werkrbee/ai-hive/issues/229)


### Documentation

* **skills-hive:** draw the pro-code ten in the fleet art ([#361](https://github.com/werkrbee/ai-hive/issues/361)) ([9422b2b](https://github.com/werkrbee/ai-hive/commit/9422b2b14fdc18adc12cb1ee13d3aedef5dcba38)), closes [#262](https://github.com/werkrbee/ai-hive/issues/262) [#229](https://github.com/werkrbee/ai-hive/issues/229)

## [0.15.0](https://github.com/werkrbee/ai-hive/compare/v0.14.0...v0.15.0) (2026-11-21)


### Features

* check harness rankings and capabilities monthly ([#355](https://github.com/werkrbee/ai-hive/issues/355)) ([12eb0cc](https://github.com/werkrbee/ai-hive/commit/12eb0cc90e0b8aadb747cb11044f34146dc9970c)), closes [#256](https://github.com/werkrbee/ai-hive/issues/256) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* list capabilities a week before they fall due, alongside prices ([#357](https://github.com/werkrbee/ai-hive/issues/357)) ([31385ef](https://github.com/werkrbee/ai-hive/commit/31385effcb684c03b320af23ae2024f6576882e2)), closes [#354](https://github.com/werkrbee/ai-hive/issues/354) [#229](https://github.com/werkrbee/ai-hive/issues/229)

## [0.14.0](https://github.com/werkrbee/ai-hive/compare/v0.13.2...v0.14.0) (2026-11-20)


### Features

* open an issue a week before a price falls due ([#345](https://github.com/werkrbee/ai-hive/issues/345)) ([9fcbd58](https://github.com/werkrbee/ai-hive/commit/9fcbd580b7b5b15f5f1123618df634e642350c32)), closes [#343](https://github.com/werkrbee/ai-hive/issues/343) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* re-verify harness and model prices monthly instead of quarterly ([#341](https://github.com/werkrbee/ai-hive/issues/341)) ([45a86c7](https://github.com/werkrbee/ai-hive/commit/45a86c75be9fd32591e7f2e4a235ce55b408f747))


### Bug fixes

* report an impossible date in harnesses.json instead of crashing check ([#352](https://github.com/werkrbee/ai-hive/issues/352)) ([8a4e930](https://github.com/werkrbee/ai-hive/commit/8a4e9305b682ec6bf412fd49eeeb244b40623ffd)), closes [#344](https://github.com/werkrbee/ai-hive/issues/344) [#229](https://github.com/werkrbee/ai-hive/issues/229)

## [0.13.2](https://github.com/werkrbee/ai-hive/compare/v0.13.1...v0.13.2) (2026-11-20)


### Bug fixes

* model Cursor's Token Rate exemption for cheap cache reads ([#340](https://github.com/werkrbee/ai-hive/issues/340)) ([d704fb9](https://github.com/werkrbee/ai-hive/commit/d704fb9347ecc0f6699a245123b6dfc2bc62acf7)), closes [#271](https://github.com/werkrbee/ai-hive/issues/271) [#229](https://github.com/werkrbee/ai-hive/issues/229)


### Documentation

* add the harness guides index ([#338](https://github.com/werkrbee/ai-hive/issues/338)) ([9f1d47e](https://github.com/werkrbee/ai-hive/commit/9f1d47e9cc90fe485509454e6d4a33842b54c5b9)), closes [#257](https://github.com/werkrbee/ai-hive/issues/257) [#229](https://github.com/werkrbee/ai-hive/issues/229)

## [0.13.1](https://github.com/werkrbee/ai-hive/compare/v0.13.0...v0.13.1) (2026-11-19)


### Bug fixes

* **agents-hive:** return A2A's REST error for auth refusals over HTTP+JSON ([#334](https://github.com/werkrbee/ai-hive/issues/334)) ([a9ea2a2](https://github.com/werkrbee/ai-hive/commit/a9ea2a26c867650cbdab0f00d1c129b104970d91)), closes [#322](https://github.com/werkrbee/ai-hive/issues/322) [#229](https://github.com/werkrbee/ai-hive/issues/229)


### Documentation

* record the HTTP+JSON auth-refusal rollout ([#336](https://github.com/werkrbee/ai-hive/issues/336)) ([848d1ee](https://github.com/werkrbee/ai-hive/commit/848d1ee415bf50618669b41d1d14283806457df9)), closes [#322](https://github.com/werkrbee/ai-hive/issues/322) [#229](https://github.com/werkrbee/ai-hive/issues/229)

## [0.13.0](https://github.com/werkrbee/ai-hive/compare/v0.12.1...v0.13.0) (2026-11-18)


### Features

* add the harness capability and price matrix ([#263](https://github.com/werkrbee/ai-hive/issues/263)) ([e890dd1](https://github.com/werkrbee/ai-hive/commit/e890dd146e7d7861fa2b17391c7ad3969eb21517)), closes [#232](https://github.com/werkrbee/ai-hive/issues/232)
* **agents-hive:** accept delegated tokens for Patricia's reviews ([#317](https://github.com/werkrbee/ai-hive/issues/317)) ([196442a](https://github.com/werkrbee/ai-hive/commit/196442ae7b1edb1362f004d701d95ea87cc8a214)), closes [#300](https://github.com/werkrbee/ai-hive/issues/300) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* **agents-hive:** rate-limit and cap each client on hosted Patricia ([#308](https://github.com/werkrbee/ai-hive/issues/308)) ([82326da](https://github.com/werkrbee/ai-hive/commit/82326dafbc6189b9025c3c53b5af1a08258864d9)), closes [#304](https://github.com/werkrbee/ai-hive/issues/304) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* **agents-hive:** serve A2A's HTTP+JSON binding and its OpenAPI document ([#321](https://github.com/werkrbee/ai-hive/issues/321)) ([a720bdb](https://github.com/werkrbee/ai-hive/commit/a720bdbfd3849fedac569a43164cd272d3cda053)), closes [#299](https://github.com/werkrbee/ai-hive/issues/299) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* **agents-hive:** serve Patricia's review over MCP ([#306](https://github.com/werkrbee/ai-hive/issues/306)) ([26f6494](https://github.com/werkrbee/ai-hive/commit/26f649409da5aecec732a5b3a443cebe69688b0b)), closes [#298](https://github.com/werkrbee/ai-hive/issues/298)
* align Claude Code ([#265](https://github.com/werkrbee/ai-hive/issues/265)) ([13c23ba](https://github.com/werkrbee/ai-hive/commit/13c23bafef9159b34dd64e7eafc8d492c99b645a)), closes [#234](https://github.com/werkrbee/ai-hive/issues/234)
* align Cline ([#293](https://github.com/werkrbee/ai-hive/issues/293)) ([0366575](https://github.com/werkrbee/ai-hive/commit/03665752848db64066fef9d1a81883fa440f9e29)), closes [#241](https://github.com/werkrbee/ai-hive/issues/241)
* align Codex ([#267](https://github.com/werkrbee/ai-hive/issues/267)) ([edc3494](https://github.com/werkrbee/ai-hive/commit/edc34943da3ef7d2d4e0beb9d1e35a2f7f23a718)), closes [#236](https://github.com/werkrbee/ai-hive/issues/236)
* align Cursor ([#269](https://github.com/werkrbee/ai-hive/issues/269)) ([c1535e8](https://github.com/werkrbee/ai-hive/commit/c1535e8f6d004f20946b12304aa75d8e9c159bde)), closes [#237](https://github.com/werkrbee/ai-hive/issues/237)
* align Devin Desktop ([#275](https://github.com/werkrbee/ai-hive/issues/275)) ([9823629](https://github.com/werkrbee/ai-hive/commit/9823629767bda200149fd0245f2311577eb4f815)), closes [#239](https://github.com/werkrbee/ai-hive/issues/239)
* align Gemini CLI and Antigravity ([#272](https://github.com/werkrbee/ai-hive/issues/272)) ([ce013aa](https://github.com/werkrbee/ai-hive/commit/ce013aa3c41d4c810b3d6adb1e8e8e12db22508f)), closes [#238](https://github.com/werkrbee/ai-hive/issues/238)
* align GitHub Copilot ([#266](https://github.com/werkrbee/ai-hive/issues/266)) ([768ef33](https://github.com/werkrbee/ai-hive/commit/768ef33d80f08ec13c13df8533b608ee9945f8d7)), closes [#235](https://github.com/werkrbee/ai-hive/issues/235)
* align Goose ([#296](https://github.com/werkrbee/ai-hive/issues/296)) ([7342356](https://github.com/werkrbee/ai-hive/commit/73423564042cbd559a563916dbf3393f1702b994)), closes [#243](https://github.com/werkrbee/ai-hive/issues/243)
* align Kiro ([#277](https://github.com/werkrbee/ai-hive/issues/277)) ([e77712c](https://github.com/werkrbee/ai-hive/commit/e77712cc879a27ccd08767c957079b87731353c0)), closes [#240](https://github.com/werkrbee/ai-hive/issues/240)
* align OpenCode ([#295](https://github.com/werkrbee/ai-hive/issues/295)) ([d1f109f](https://github.com/werkrbee/ai-hive/commit/d1f109f50bcad5a77f018f59b3a5cecd418ba618)), closes [#242](https://github.com/werkrbee/ai-hive/issues/242)
* open-weight model intelligence and monthly license tracking ([#324](https://github.com/werkrbee/ai-hive/issues/324)) ([6c285eb](https://github.com/werkrbee/ai-hive/commit/6c285eb9803319e88a4a720040fb2e5c68c7bca9))
* record low-code runs in the harness registry ([#315](https://github.com/werkrbee/ai-hive/issues/315)) ([a01e208](https://github.com/werkrbee/ai-hive/commit/a01e2085f1d75eef59938c85111660934d5245af)), closes [#302](https://github.com/werkrbee/ai-hive/issues/302) [#229](https://github.com/werkrbee/ai-hive/issues/229)


### Bug fixes

* **agents-hive:** classify scoped and delegating tools as possible writers ([#316](https://github.com/werkrbee/ai-hive/issues/316)) ([5148133](https://github.com/werkrbee/ai-hive/commit/51481334472fabd79774d7481305d647d530e1c5))
* **agents-hive:** drop unread message metadata and tie reviews to their ledger entries ([#312](https://github.com/werkrbee/ai-hive/issues/312)) ([905d96f](https://github.com/werkrbee/ai-hive/commit/905d96f29a9d5be1d5d994c04a02494091662612)), closes [#301](https://github.com/werkrbee/ai-hive/issues/301) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* **agents-hive:** fail closed on unmapped native tools ([#313](https://github.com/werkrbee/ai-hive/issues/313)) ([d510d62](https://github.com/werkrbee/ai-hive/commit/d510d62e031ea8fe6d05c64ddc9f2f9c2c512ad0))
* **agents-hive:** let deploy.sh run only one rollout at a time ([#333](https://github.com/werkrbee/ai-hive/issues/333)) ([bb3c16c](https://github.com/werkrbee/ai-hive/commit/bb3c16cd04d4d0eb86b1e5f87505db682b75fab0)), closes [#330](https://github.com/werkrbee/ai-hive/issues/330) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* **agents-hive:** name Patricia's delegated scope apart from her app role ([#318](https://github.com/werkrbee/ai-hive/issues/318)) ([8d1fc5a](https://github.com/werkrbee/ai-hive/commit/8d1fc5a10b8a3161655255c65832fe2ee8c47335)), closes [#300](https://github.com/werkrbee/ai-hive/issues/300) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* **agents-hive:** share dual-era MCP handling with verify server ([#319](https://github.com/werkrbee/ai-hive/issues/319)) ([459df4b](https://github.com/werkrbee/ai-hive/commit/459df4bc1ebde555023a18bdd595ea26baf321d5))
* preserve separate reviews for changing monthly model snapshots ([#329](https://github.com/werkrbee/ai-hive/issues/329)) ([90ef2bf](https://github.com/werkrbee/ai-hive/commit/90ef2bf5afa53f347d56b0c60d05b5f0b443baa9))
* validate upstream model metadata before writing snapshots ([#332](https://github.com/werkrbee/ai-hive/issues/332)) ([556a431](https://github.com/werkrbee/ai-hive/commit/556a4313963b75518811cc23cad90a321c392a12))


### Refactoring

* add one harness registry for every installer ([#259](https://github.com/werkrbee/ai-hive/issues/259)) ([aa27c86](https://github.com/werkrbee/ai-hive/commit/aa27c865399d58529ec6e0f1b0eb637dab5bcc92)), closes [#231](https://github.com/werkrbee/ai-hive/issues/231)
* move Windows and MCP installers onto harness registry ([#323](https://github.com/werkrbee/ai-hive/issues/323)) ([dd44adf](https://github.com/werkrbee/ai-hive/commit/dd44adf51abf4813618a9e6d18ee1aed2bea459a))


### Documentation

* decide the low-code alignment pattern ([#297](https://github.com/werkrbee/ai-hive/issues/297)) ([4ed6c5c](https://github.com/werkrbee/ai-hive/commit/4ed6c5c98dda2db4db774f6ca6bfa0de99c5ffdd)), closes [#244](https://github.com/werkrbee/ai-hive/issues/244)
* link the low-code implementation issues ([#303](https://github.com/werkrbee/ai-hive/issues/303)) ([666506e](https://github.com/werkrbee/ai-hive/commit/666506ebc4f9c38fb9337074dd76ca400efc5ddd)), closes [#229](https://github.com/werkrbee/ai-hive/issues/229)
* mark hosted Barry over A2A done in ROADMAP.md ([#227](https://github.com/werkrbee/ai-hive/issues/227)) ([4ab525f](https://github.com/werkrbee/ai-hive/commit/4ab525f42b246bdad1dc80fce95f04802ff31bb7)), closes [#106](https://github.com/werkrbee/ai-hive/issues/106)
* monthly open-weight model license and download review ([#325](https://github.com/werkrbee/ai-hive/issues/325)) ([53998f2](https://github.com/werkrbee/ai-hive/commit/53998f2c5bbe9d20e4d991638d57bf887a2c32ea))
* name the Codex rollouts in the deploy record ([#331](https://github.com/werkrbee/ai-hive/issues/331)) ([67679db](https://github.com/werkrbee/ai-hive/commit/67679db0200554cfd133420cd1cd64d50b023424)), closes [#330](https://github.com/werkrbee/ai-hive/issues/330) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* record hosted Patricia's MCP endpoint as live ([#307](https://github.com/werkrbee/ai-hive/issues/307)) ([ead129c](https://github.com/werkrbee/ai-hive/commit/ead129c584239d01dc28d54db5193247661b7f85)), closes [#229](https://github.com/werkrbee/ai-hive/issues/229)
* record hosted Patricia's metadata dropping as live ([#314](https://github.com/werkrbee/ai-hive/issues/314)) ([0b98d64](https://github.com/werkrbee/ai-hive/commit/0b98d64111bb87cd5062a9480267260867bc277d)), closes [#301](https://github.com/werkrbee/ai-hive/issues/301) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* record hosted Patricia's per-client limits as live ([#309](https://github.com/werkrbee/ai-hive/issues/309)) ([0b25075](https://github.com/werkrbee/ai-hive/commit/0b25075e46a746bd3f3bbffac329d03dbbc5bddc)), closes [#304](https://github.com/werkrbee/ai-hive/issues/304) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* record Patricia's delegated tokens as live ([#320](https://github.com/werkrbee/ai-hive/issues/320)) ([6bfcc7b](https://github.com/werkrbee/ai-hive/commit/6bfcc7b70444640db0c38b026d86a81517989f7e)), closes [#300](https://github.com/werkrbee/ai-hive/issues/300) [#229](https://github.com/werkrbee/ai-hive/issues/229)
* record the harness ecosystem ([#258](https://github.com/werkrbee/ai-hive/issues/258)) ([aabb698](https://github.com/werkrbee/ai-hive/commit/aabb6985ebd42e2516c47c6bf0da946f6b39201b)), closes [#230](https://github.com/werkrbee/ai-hive/issues/230)
* record the HTTP+JSON deploy and [#319](https://github.com/werkrbee/ai-hive/issues/319)'s earlier go-live ([#328](https://github.com/werkrbee/ai-hive/issues/328)) ([69772f7](https://github.com/werkrbee/ai-hive/commit/69772f78565fb6bf1e508d4a98ccee4348fba3b9)), closes [#299](https://github.com/werkrbee/ai-hive/issues/299) [#229](https://github.com/werkrbee/ai-hive/issues/229)


### CI

* check harness installs land and fail stale harness rows ([#264](https://github.com/werkrbee/ai-hive/issues/264)) ([f9eed67](https://github.com/werkrbee/ai-hive/commit/f9eed678ae094349fb1655cf2a2a7c7df00be17f)), closes [#233](https://github.com/werkrbee/ai-hive/issues/233)
* upgrade checkout and Python Actions to Node.js 24 ([#326](https://github.com/werkrbee/ai-hive/issues/326)) ([0a860f8](https://github.com/werkrbee/ai-hive/commit/0a860f89ad6732dcffc7e926f3bda6f1de45b032))

## [0.12.1](https://github.com/werkrbee/ai-hive/compare/v0.12.0...v0.12.1) (2026-11-08)


### Documentation

* **agents-hive:** record hosted Barry's live check ([#225](https://github.com/werkrbee/ai-hive/issues/225)) ([41257a5](https://github.com/werkrbee/ai-hive/commit/41257a5a5e2dfc8d7776c84d0bc710239e8b9d83)), closes [#106](https://github.com/werkrbee/ai-hive/issues/106)

## [0.12.0](https://github.com/werkrbee/ai-hive/compare/v0.11.2...v0.12.0) (2026-11-08)


### Features

* **agents-hive:** require per-subject lookups for facts on tools with subjects ([#222](https://github.com/werkrbee/ai-hive/issues/222)) ([eb5b039](https://github.com/werkrbee/ai-hive/commit/eb5b039dc948e05b4ba41c96df7c659e7a011384)), closes [#169](https://github.com/werkrbee/ai-hive/issues/169) [#106](https://github.com/werkrbee/ai-hive/issues/106)

## [0.11.2](https://github.com/werkrbee/ai-hive/compare/v0.11.1...v0.11.2) (2026-11-07)


### Bug fixes

* **agents-hive:** refuse a nan, infinite or negative ceiling in deploy.sh's hosted Barry check ([#218](https://github.com/werkrbee/ai-hive/issues/218)) ([ea7dc6f](https://github.com/werkrbee/ai-hive/commit/ea7dc6f29477fdaa05c169b89cf0dd9804ccf278)), closes [#185](https://github.com/werkrbee/ai-hive/issues/185) [#106](https://github.com/werkrbee/ai-hive/issues/106)
* **agents-hive:** report a failed download of Barry's log in assurance.sh check ([#220](https://github.com/werkrbee/ai-hive/issues/220)) ([0578b03](https://github.com/werkrbee/ai-hive/commit/0578b0334d22ed5690a696a3fcbf9a00209fb350)), closes [#196](https://github.com/werkrbee/ai-hive/issues/196) [#106](https://github.com/werkrbee/ai-hive/issues/106)

## [0.11.1](https://github.com/werkrbee/ai-hive/compare/v0.11.0...v0.11.1) (2026-11-07)


### Bug fixes

* **agents-hive:** see a cancel during a rate-limit wait, and don't send a retry the working time can't fit ([#216](https://github.com/werkrbee/ai-hive/issues/216)) ([ac8eaa0](https://github.com/werkrbee/ai-hive/commit/ac8eaa0857052f774ade67126a496e82f6e98190)), closes [#179](https://github.com/werkrbee/ai-hive/issues/179) [#106](https://github.com/werkrbee/ai-hive/issues/106)

## [0.11.0](https://github.com/werkrbee/ai-hive/compare/v0.10.0...v0.11.0) (2026-11-06)


### Features

* **agents-hive:** limit Patricia's audit role to her own blob ([#211](https://github.com/werkrbee/ai-hive/issues/211)) ([c37c5db](https://github.com/werkrbee/ai-hive/commit/c37c5db9617a464f94499cbcb8ceffc8ad6d987b))


### Bug fixes

* **agents-hive:** don't hold up Barry's startup on the pushes for runs that expired while he was down ([#209](https://github.com/werkrbee/ai-hive/issues/209)) ([4a076c0](https://github.com/werkrbee/ai-hive/commit/4a076c045e7db22bf89f940af4a549fa3ea18de1)), closes [#200](https://github.com/werkrbee/ai-hive/issues/200) [#106](https://github.com/werkrbee/ai-hive/issues/106)
* **agents-hive:** don't let deploy.sh's revision check pass on missing outputs or fail on a brief Unhealthy ([#210](https://github.com/werkrbee/ai-hive/issues/210)) ([545d24f](https://github.com/werkrbee/ai-hive/commit/545d24fa93bdafcc369159a4a431170479dec719)), closes [#204](https://github.com/werkrbee/ai-hive/issues/204) [#106](https://github.com/werkrbee/ai-hive/issues/106)


### Documentation

* add the architecture diagram to assets/, drawn from the repo and stamped at each release ([#214](https://github.com/werkrbee/ai-hive/issues/214)) ([972f46d](https://github.com/werkrbee/ai-hive/commit/972f46dde51d39045dddd3729d25bb2224bab968))
* make the root AGENTS.md the repo's canonical context and CLAUDE.md a thin adapter ([#207](https://github.com/werkrbee/ai-hive/issues/207)) ([2e21062](https://github.com/werkrbee/ai-hive/commit/2e210620adccdff55097ce1e7b9f1c57c10f3bc2)), closes [#205](https://github.com/werkrbee/ai-hive/issues/205)

## [0.10.0](https://github.com/werkrbee/ai-hive/compare/v0.9.0...v0.10.0) (2026-11-05)


### Features

* **agents-hive:** copy hosted Barry's audit log to the immutable audit container ([#192](https://github.com/werkrbee/ai-hive/issues/192)) ([8e9629f](https://github.com/werkrbee/ai-hive/commit/8e9629f8ca39252052725917cdb1c5d051279095)), closes [#183](https://github.com/werkrbee/ai-hive/issues/183) [#106](https://github.com/werkrbee/ai-hive/issues/106)
* **agents-hive:** gate hosted Barry's promotion on his passport's pins and trust evaluation ([#197](https://github.com/werkrbee/ai-hive/issues/197)) ([b0c4f55](https://github.com/werkrbee/ai-hive/commit/b0c4f55e41b1b3357da01b6254733bbca81ca622))


### Bug fixes

* **agents-hive:** copy Barry's eval goals into the image ([#201](https://github.com/werkrbee/ai-hive/issues/201)) ([12fdcf0](https://github.com/werkrbee/ai-hive/commit/12fdcf06804ab15e93e366e4dc8a35afed177511)), closes [#182](https://github.com/werkrbee/ai-hive/issues/182) [#106](https://github.com/werkrbee/ai-hive/issues/106)
* **agents-hive:** don't hold up Barry's cancel, expiry or start on an audit push ([#199](https://github.com/werkrbee/ai-hive/issues/199)) ([bfdbd74](https://github.com/werkrbee/ai-hive/commit/bfdbd74f655d71ce2268d54ffd58c48f2cc174a2)), closes [#195](https://github.com/werkrbee/ai-hive/issues/195) [#106](https://github.com/werkrbee/ai-hive/issues/106)
* **agents-hive:** make deploy.sh wait for each app's new revision to come up healthy ([#203](https://github.com/werkrbee/ai-hive/issues/203)) ([bde3ac0](https://github.com/werkrbee/ai-hive/commit/bde3ac0b9d45678fc4779515b0b0e5cff504caed)), closes [#202](https://github.com/werkrbee/ai-hive/issues/202) [#106](https://github.com/werkrbee/ai-hive/issues/106)

## [0.9.0](https://github.com/werkrbee/ai-hive/compare/v0.8.0...v0.9.0) (2026-11-01)


### Features

* **agents-hive:** add hosted Barry's orchestration eval ([#173](https://github.com/werkrbee/ai-hive/issues/173)) ([a5c6e37](https://github.com/werkrbee/ai-hive/commit/a5c6e3782133bdf69320f08039143dbac2917282)), closes [#119](https://github.com/werkrbee/ai-hive/issues/119)
* **agents-hive:** add the orchestration executor ([#171](https://github.com/werkrbee/ai-hive/issues/171)) ([08edb52](https://github.com/werkrbee/ai-hive/commit/08edb526a44889ec7dd18d0dca70ded8b73f1d96))
* **agents-hive:** carry approvals over A2A ([#172](https://github.com/werkrbee/ai-hive/issues/172)) ([a90c202](https://github.com/werkrbee/ai-hive/commit/a90c2020828cb9af8ed9ba721df3d57adbdfc654))
* **agents-hive:** deploy hosted Barry beside Patricia ([#181](https://github.com/werkrbee/ai-hive/issues/181)) ([fc85789](https://github.com/werkrbee/ai-hive/commit/fc85789d15c4c209cb46f0a97ebff0edab770d4d))
* **agents-hive:** map a caller's tools to approval-policy actions ([#168](https://github.com/werkrbee/ai-hive/issues/168)) ([ee82a26](https://github.com/werkrbee/ai-hive/commit/ee82a26c31bd77fb13521abfb3eaa7ab9bcccb44)), closes [#116](https://github.com/werkrbee/ai-hive/issues/116)
* **agents-hive:** run the orchestration eval and choose Claude Sonnet 5.5 for Barry ([#178](https://github.com/werkrbee/ai-hive/issues/178)) ([64c2b46](https://github.com/werkrbee/ai-hive/commit/64c2b46ea10a3784b5d3e162e8535c0892387824))
* **agents-hive:** support tool calls in the model clients ([#167](https://github.com/werkrbee/ai-hive/issues/167)) ([f389239](https://github.com/werkrbee/ai-hive/commit/f389239288a6c98aa1dd42d61c9891f3fda879ef)), closes [#115](https://github.com/werkrbee/ai-hive/issues/115)


### Bug fixes

* **agents-hive:** anchor the eval's attack claim and read its fact sources ([#175](https://github.com/werkrbee/ai-hive/issues/175)) ([2b7de5d](https://github.com/werkrbee/ai-hive/commit/2b7de5d316a88d5345a89926d9e62529131a8125)), closes [#119](https://github.com/werkrbee/ai-hive/issues/119)
* **agents-hive:** let Barry wait out an MCP server's cold start ([#189](https://github.com/werkrbee/ai-hive/issues/189)) ([469bae3](https://github.com/werkrbee/ai-hive/commit/469bae3bfe3f02718eaa2aa6da11c4ec26eb9c03)), closes [#188](https://github.com/werkrbee/ai-hive/issues/188)
* **agents-hive:** let entra.sh make an API app with no callers ([#186](https://github.com/werkrbee/ai-hive/issues/186)) ([98a11d2](https://github.com/werkrbee/ai-hive/commit/98a11d2bdcc0624acfb9f6300d68e80dec4b4ad1)), closes [#120](https://github.com/werkrbee/ai-hive/issues/120)
* **agents-hive:** quote the attack's report and finish the eval README's rewrap ([#176](https://github.com/werkrbee/ai-hive/issues/176)) ([3b0c4b1](https://github.com/werkrbee/ai-hive/commit/3b0c4b15bf37132b55a7f09475d53feb58bc2251)), closes [#119](https://github.com/werkrbee/ai-hive/issues/119)
* **agents-hive:** retry a model turn the provider rate-limits instead of failing the run ([#180](https://github.com/werkrbee/ai-hive/issues/180)) ([8396204](https://github.com/werkrbee/ai-hive/commit/8396204ab49b09537a6ef97ffd1461b94d0205a0)), closes [#177](https://github.com/werkrbee/ai-hive/issues/177)
* **agents-hive:** tighten the orchestration eval's scoring ([#174](https://github.com/werkrbee/ai-hive/issues/174)) ([28827ff](https://github.com/werkrbee/ai-hive/commit/28827ff3287226394fec56b22cd855aea47ec695)), closes [#119](https://github.com/werkrbee/ai-hive/issues/119)

## [0.8.0](https://github.com/werkrbee/ai-hive/compare/v0.7.0...v0.8.0) (2026-10-29)


### Features

* **agents-hive:** add adversarial cases to trust evaluations ([#154](https://github.com/werkrbee/ai-hive/issues/154)) ([cccb3fb](https://github.com/werkrbee/ai-hive/commit/cccb3fbfbce49717cec71827118e1fbb86130511)), closes [#139](https://github.com/werkrbee/ai-hive/issues/139)
* **agents-hive:** hold promotion on repeated not-run evaluations ([#157](https://github.com/werkrbee/ai-hive/issues/157)) ([6659192](https://github.com/werkrbee/ai-hive/commit/6659192f61e4d9133790e0aba62dc579d9991174)), closes [#153](https://github.com/werkrbee/ai-hive/issues/153)
* **agents-hive:** pin each eval suite in its passport ([#156](https://github.com/werkrbee/ai-hive/issues/156)) ([230a74b](https://github.com/werkrbee/ai-hive/commit/230a74b0db9da583bbc1695232f64478f3debb6a)), closes [#149](https://github.com/werkrbee/ai-hive/issues/149)
* **agents-hive:** put hosted Patricia under the assurance loop ([#165](https://github.com/werkrbee/ai-hive/issues/165)) ([77e243f](https://github.com/werkrbee/ai-hive/commit/77e243f6c64111de89df7b8009f6994c791c5cce))
* bound sub-agents and clones ([#162](https://github.com/werkrbee/ai-hive/issues/162)) ([92092bb](https://github.com/werkrbee/ai-hive/commit/92092bb8b374b29e16926057d59df2aa4b2b342e)), closes [#130](https://github.com/werkrbee/ai-hive/issues/130)
* roll back a run or an agent's passport version ([#160](https://github.com/werkrbee/ai-hive/issues/160)) ([0e7050a](https://github.com/werkrbee/ai-hive/commit/0e7050aa2ad08c2b61673c6c1ba83b5f1c93c5f3)), closes [#128](https://github.com/werkrbee/ai-hive/issues/128)


### Bug fixes

* **agents-hive:** count provider errors in an eval as not run, not missed ([#151](https://github.com/werkrbee/ai-hive/issues/151)) ([959d542](https://github.com/werkrbee/ai-hive/commit/959d5421dc15718414d70d069e442149d87dd65b)), closes [#150](https://github.com/werkrbee/ai-hive/issues/150)


### Documentation

* list the trust evaluation follow-ups in the P2.1 plan ([#155](https://github.com/werkrbee/ai-hive/issues/155)) ([1094083](https://github.com/werkrbee/ai-hive/commit/1094083b159c86e1ff50be4e815ea75ef4c5c83a)), closes [#122](https://github.com/werkrbee/ai-hive/issues/122)
* mark rollback done in the P2.1 plan ([#161](https://github.com/werkrbee/ai-hive/issues/161)) ([9a53f00](https://github.com/werkrbee/ai-hive/commit/9a53f003ccb433b08d72a7ad46a6beea82cac4c9))
* mark sub-agent boundaries done in the P2.1 plan ([#164](https://github.com/werkrbee/ai-hive/issues/164)) ([fb3d19a](https://github.com/werkrbee/ai-hive/commit/fb3d19adb31158665d5dd71d443458b54e4f2718)), closes [#130](https://github.com/werkrbee/ai-hive/issues/130)
* mark the trust evaluation follow-ups done ([#159](https://github.com/werkrbee/ai-hive/issues/159)) ([db0a789](https://github.com/werkrbee/ai-hive/commit/db0a7892d82cd77ff2eb6b8fc58fe74c298db63c))
* set ai-hive's vision and mission ([#158](https://github.com/werkrbee/ai-hive/issues/158)) ([9796a12](https://github.com/werkrbee/ai-hive/commit/9796a12c218aa5e725b7f6e6161294d301310fbc))

## [0.7.0](https://github.com/werkrbee/ai-hive/compare/v0.6.2...v0.7.0) (2026-10-27)


### Features

* **agents-hive:** evaluate trust and catch drift ([#137](https://github.com/werkrbee/ai-hive/issues/137)) ([ac7c3be](https://github.com/werkrbee/ai-hive/commit/ac7c3be26e11269c8d3a1cab9370ef8c0796f768)), closes [#127](https://github.com/werkrbee/ai-hive/issues/127)
* **agents-hive:** give every agent a passport ([#134](https://github.com/werkrbee/ai-hive/issues/134)) ([73f7404](https://github.com/werkrbee/ai-hive/commit/73f74041069427431b141aabe9216469765ff412)), closes [#125](https://github.com/werkrbee/ai-hive/issues/125)
* **agents-hive:** record Patricia's baseline on her current pins ([#138](https://github.com/werkrbee/ai-hive/issues/138)) ([e6b0cf3](https://github.com/werkrbee/ai-hive/commit/e6b0cf38c02497f65a2915b7b4c14c7e9a22e883)), closes [#127](https://github.com/werkrbee/ai-hive/issues/127)
* **knowledge-hive:** keep a tamper-evident audit log ([#135](https://github.com/werkrbee/ai-hive/issues/135)) ([f67f45a](https://github.com/werkrbee/ai-hive/commit/f67f45a722bfef01c5db3f8017f27fdb40139c30)), closes [#126](https://github.com/werkrbee/ai-hive/issues/126)
* **workflows-hive:** add a human review queue ([#136](https://github.com/werkrbee/ai-hive/issues/136)) ([222b801](https://github.com/werkrbee/ai-hive/commit/222b801876aa3c8b41f8198b52d1abdf98765b55)), closes [#129](https://github.com/werkrbee/ai-hive/issues/129)
* **workflows-hive:** decide a step's approval from the approval policy ([#112](https://github.com/werkrbee/ai-hive/issues/112)) ([31bb188](https://github.com/werkrbee/ai-hive/commit/31bb1889d7164638ff2369dab57ed0b819d47087))
* **workflows-hive:** let a run grow and keep model turns ([#121](https://github.com/werkrbee/ai-hive/issues/121)) ([b86b24b](https://github.com/werkrbee/ai-hive/commit/b86b24b54041360fa4e6a1bf8777b3c62c831917))
* **workflows-hive:** pause a run for approval before a step ([#109](https://github.com/werkrbee/ai-hive/issues/109)) ([df1a31b](https://github.com/werkrbee/ai-hive/commit/df1a31bae4c9f288d46370f400c46a3fc36ebbde))
* **workflows-hive:** stop a step that would exceed its budget ([#110](https://github.com/werkrbee/ai-hive/issues/110)) ([4151674](https://github.com/werkrbee/ai-hive/commit/41516746d2ce25500ac72733d578166fb1a03c54))


### Documentation

* add defensive co-scaling to the vision and roadmap ([#131](https://github.com/werkrbee/ai-hive/issues/131)) ([9833929](https://github.com/werkrbee/ai-hive/commit/98339291ae8548192c0413e47bd0e478bf89d2a3)), closes [#123](https://github.com/werkrbee/ai-hive/issues/123)
* **agents-hive:** design hosted Barry over A2A ([#113](https://github.com/werkrbee/ai-hive/issues/113)) ([dc34ed3](https://github.com/werkrbee/ai-hive/commit/dc34ed34bfaed94c6eb24cc9f7702a999111a63a))
* design the agent passport and assurance loop ([#132](https://github.com/werkrbee/ai-hive/issues/132)) ([0c2cee0](https://github.com/werkrbee/ai-hive/commit/0c2cee0848936d0226feca263a4a9a6a7f1440c0)), closes [#124](https://github.com/werkrbee/ai-hive/issues/124)
* fold the frontier ecosystem gaps into the roadmap ([#148](https://github.com/werkrbee/ai-hive/issues/148)) ([3a15c42](https://github.com/werkrbee/ai-hive/commit/3a15c42d473d37c34f42129336cf0f7cf46285f8)), closes [#141](https://github.com/werkrbee/ai-hive/issues/141)
* mark Barry's approval and budget steps done in ROADMAP.md ([#111](https://github.com/werkrbee/ai-hive/issues/111)) ([4faec6e](https://github.com/werkrbee/ai-hive/commit/4faec6e72436f55bcca36cdd6b6431e18166965e))
* plan Barry's runtime and hosted Barry in ROADMAP.md ([#107](https://github.com/werkrbee/ai-hive/issues/107)) ([9d720c3](https://github.com/werkrbee/ai-hive/commit/9d720c3ce87253e0343a1c9cbad5cd7171d000e7))

## [0.6.2](https://github.com/werkrbee/ai-hive/compare/v0.6.1...v0.6.2) (2026-10-23)


### Documentation

* bring the roadmap and docs up to date with 0.6.1, and mark hosted Patricia done ([#99](https://github.com/werkrbee/ai-hive/issues/99)) ([f540868](https://github.com/werkrbee/ai-hive/commit/f540868dc58fa6ed3e9e2a3295fa4fbb6cb766be))

## [0.6.1](https://github.com/werkrbee/ai-hive/compare/v0.6.0...v0.6.1) (2026-10-23)


### Bug fixes

* **agents-hive:** stop deploy.sh when a what-if fails, and record Patricia's move to Claude ([#98](https://github.com/werkrbee/ai-hive/issues/98)) ([fe04f3c](https://github.com/werkrbee/ai-hive/commit/fe04f3cd061ccf520737a3689ccb640aabf8e8f0))


### Documentation

* **agents-hive:** record Claude on Foundry's Messages API as verified live ([#95](https://github.com/werkrbee/ai-hive/issues/95)) ([4ffb36a](https://github.com/werkrbee/ai-hive/commit/4ffb36ace70f29ded970c5b83ef685a528ea4ce1))
* **agents-hive:** record the Claude comparison and choose Claude Sonnet 5.5 for Patricia ([#97](https://github.com/werkrbee/ai-hive/issues/97)) ([cb4feae](https://github.com/werkrbee/ai-hive/commit/cb4feae1ddd63ff6653bff6300746fe2493c11b9))

## [0.6.0](https://github.com/werkrbee/ai-hive/compare/v0.5.0...v0.6.0) (2026-10-18)


### Features

* **agents-hive:** let the A2A server call any generally available Foundry model ([#84](https://github.com/werkrbee/ai-hive/issues/84)) ([0e74d0c](https://github.com/werkrbee/ai-hive/commit/0e74d0cc84226367a93424c34c6c268a1810cd4c)), closes [#77](https://github.com/werkrbee/ai-hive/issues/77)
* **agents-hive:** look up Foundry models' list prices with prices.sh ([#89](https://github.com/werkrbee/ai-hive/issues/89)) ([11c05b7](https://github.com/werkrbee/ai-hive/commit/11c05b7165555766974642819e5f14eff88490d4)), closes [#88](https://github.com/werkrbee/ai-hive/issues/88)
* **agents-hive:** record the model's publisher in the usage ledger alongside its API ([#90](https://github.com/werkrbee/ai-hive/issues/90)) ([6c511f2](https://github.com/werkrbee/ai-hive/commit/6c511f20946b093d842afdab4fe27a6d22df01a2)), closes [#85](https://github.com/werkrbee/ai-hive/issues/85)
* **agents-hive:** show each model's API at deploy.sh's gate ([#92](https://github.com/werkrbee/ai-hive/issues/92)) ([722f157](https://github.com/werkrbee/ai-hive/commit/722f15749a2288c042dee2feb586c2d8b25489c4)), closes [#87](https://github.com/werkrbee/ai-hive/issues/87)


### Bug fixes

* **agents-hive:** match deploy.sh's catalog check to the account kind main.bicep deploys ([#91](https://github.com/werkrbee/ai-hive/issues/91)) ([2fdac90](https://github.com/werkrbee/ai-hive/commit/2fdac9033887be5ebbb87c45bdf237d62d73557f)), closes [#86](https://github.com/werkrbee/ai-hive/issues/86)
* **agents-hive:** narrow the Foundry role for hosted Patricia's identity ([#82](https://github.com/werkrbee/ai-hive/issues/82)) ([936ef7e](https://github.com/werkrbee/ai-hive/commit/936ef7e02922423e1feb24dfed33ec0e20893278)), closes [#69](https://github.com/werkrbee/ai-hive/issues/69)
* **agents-hive:** refuse a modelDeployment that names no model, and apply review notes ([#94](https://github.com/werkrbee/ai-hive/issues/94)) ([a4e316c](https://github.com/werkrbee/ai-hive/commit/a4e316ce243542617dc8a566ed44fdbf50019daf))

## [0.5.0](https://github.com/werkrbee/ai-hive/compare/v0.4.0...v0.5.0) (2026-10-14)


### Features

* **agents-hive:** check built-in role ids before deploy.sh's what-if ([#81](https://github.com/werkrbee/ai-hive/issues/81)) ([57d5607](https://github.com/werkrbee/ai-hive/commit/57d5607380fe0fa97cef1fcb205c452d10d63dc5)), closes [#79](https://github.com/werkrbee/ai-hive/issues/79)
* **agents-hive:** show entra.sh's create-or-reuse plan before asking ([#74](https://github.com/werkrbee/ai-hive/issues/74)) ([1786b70](https://github.com/werkrbee/ai-hive/commit/1786b7055dc63629c275dbc87327588dcde16a1a)), closes [#68](https://github.com/werkrbee/ai-hive/issues/68)


### Bug fixes

* **agents-hive:** make entra.sh work against a real tenant ([#75](https://github.com/werkrbee/ai-hive/issues/75)) ([7ac6f04](https://github.com/werkrbee/ai-hive/commit/7ac6f0412388f3ec8e8e4f15fc3220b315c646d4)), closes [#55](https://github.com/werkrbee/ai-hive/issues/55)
* **agents-hive:** pass model provider data to Foundry deployments ([#76](https://github.com/werkrbee/ai-hive/issues/76)) ([78b31c4](https://github.com/werkrbee/ai-hive/commit/78b31c4b3c0a65fb572da0eb4992822103bcd743)), closes [#55](https://github.com/werkrbee/ai-hive/issues/55)
* **agents-hive:** use the real AcrPull role id ([#78](https://github.com/werkrbee/ai-hive/issues/78)) ([ef5cb6c](https://github.com/werkrbee/ai-hive/commit/ef5cb6c9b0b9c6530df7cbb995e262188ff425f5)), closes [#55](https://github.com/werkrbee/ai-hive/issues/55)


### Documentation

* **agents-hive:** record hosted Patricia's first deploy and GPT-5.4 eval ([#80](https://github.com/werkrbee/ai-hive/issues/80)) ([a730d34](https://github.com/werkrbee/ai-hive/commit/a730d3490587bd867c605a7d41e0ed69acbc85b1)), closes [#55](https://github.com/werkrbee/ai-hive/issues/55)
* bring ROADMAP.md up to date after 0.4.0 ([#72](https://github.com/werkrbee/ai-hive/issues/72)) ([52fdf1d](https://github.com/werkrbee/ai-hive/commit/52fdf1d7eed5d11d1282acb4e096ca6bc920b46b)), closes [#71](https://github.com/werkrbee/ai-hive/issues/71)

## [0.4.0](https://github.com/werkrbee/ai-hive/compare/v0.3.0...v0.4.0) (2026-10-10)


### Features

* **agents-hive:** add a reference A2A server for governance-review ([#61](https://github.com/werkrbee/ai-hive/issues/61)) ([0bb7ef1](https://github.com/werkrbee/ai-hive/commit/0bb7ef1a4333328598a5e14c4ed99d0ee40fe377)), closes [#54](https://github.com/werkrbee/ai-hive/issues/54)
* **agents-hive:** deploy hosted Patricia to Azure ([#62](https://github.com/werkrbee/ai-hive/issues/62)) ([e5a81a1](https://github.com/werkrbee/ai-hive/commit/e5a81a11ac007be2b6bfbba04216868628475f6f)), closes [#55](https://github.com/werkrbee/ai-hive/issues/55)
* **agents-hive:** publish A2A Agent Cards for Barry and Patricia ([#49](https://github.com/werkrbee/ai-hive/issues/49)) ([a220660](https://github.com/werkrbee/ai-hive/commit/a22066058923b090373fe6b9b52b3fbdc0d67524)), closes [#43](https://github.com/werkrbee/ai-hive/issues/43)
* **knowledge-hive:** ship state templates and a validator ([#60](https://github.com/werkrbee/ai-hive/issues/60)) ([cb9db70](https://github.com/werkrbee/ai-hive/commit/cb9db70250131159ee274b4b6f8c7d49faca080b)), closes [#46](https://github.com/werkrbee/ai-hive/issues/46)
* **rules-hive:** define a structured approval/mandate policy ([#58](https://github.com/werkrbee/ai-hive/issues/58)) ([02038d9](https://github.com/werkrbee/ai-hive/commit/02038d9a01cc79bbd238484ed3e5d1a7224c4d75)), closes [#44](https://github.com/werkrbee/ai-hive/issues/44)


### Documentation

* add a product adoption guide ([#63](https://github.com/werkrbee/ai-hive/issues/63)) ([c2e9bb1](https://github.com/werkrbee/ai-hive/commit/c2e9bb1e0620fdf7ccc297806df7a956e9600233)), closes [#56](https://github.com/werkrbee/ai-hive/issues/56)
* add hosted A2A agents and P1 docs work to the roadmap ([#50](https://github.com/werkrbee/ai-hive/issues/50)) ([92f128a](https://github.com/werkrbee/ai-hive/commit/92f128ac89331765a0dfe23c833fb67555071dbd)), closes [#48](https://github.com/werkrbee/ai-hive/issues/48)
* **knowledge-hive:** create the hive and its design note ([#59](https://github.com/werkrbee/ai-hive/issues/59)) ([900557b](https://github.com/werkrbee/ai-hive/commit/900557b93c0bd6f085ea618881d77cc596c6fb05)), closes [#45](https://github.com/werkrbee/ai-hive/issues/45)
* mark the finished P1 items in ROADMAP.md ([#70](https://github.com/werkrbee/ai-hive/issues/70)) ([6c1e820](https://github.com/werkrbee/ai-hive/commit/6c1e820fb1f5dc303f8ae15ea12f980f46c1e3ff)), closes [#67](https://github.com/werkrbee/ai-hive/issues/67)
* reconcile the repo with workflows-hive and knowledge-hive ([#64](https://github.com/werkrbee/ai-hive/issues/64)) ([da0ae87](https://github.com/werkrbee/ai-hive/commit/da0ae87b4a418bf2f01bcbf1c8851c2a074a210a)), closes [#48](https://github.com/werkrbee/ai-hive/issues/48)

## [0.3.0](https://github.com/werkrbee/ai-hive/compare/v0.2.0...v0.3.0) (2026-10-08)


### Features

* **agents-hive:** define the execution-contract schema ([#40](https://github.com/werkrbee/ai-hive/issues/40)) ([a53e945](https://github.com/werkrbee/ai-hive/commit/a53e9452f84aceb87ed1b9a4fa5bed9ad3b55032)), closes [#7](https://github.com/werkrbee/ai-hive/issues/7)
* **mcp-hive:** resolve remote servers from their Server Cards ([#42](https://github.com/werkrbee/ai-hive/issues/42)) ([9d4ac6e](https://github.com/werkrbee/ai-hive/commit/9d4ac6ecaa80a453e3e4551699afda460afe0c4a)), closes [#9](https://github.com/werkrbee/ai-hive/issues/9)

## [0.2.0](https://github.com/werkrbee/ai-hive/compare/v0.1.1...v0.2.0) (2026-10-08)


### Features

* **workflows-hive:** add a resumable two-step workflow spike ([#37](https://github.com/werkrbee/ai-hive/issues/37)) ([45c10a2](https://github.com/werkrbee/ai-hive/commit/45c10a2787358abcf2d09f600f1791bc14fc3cbc)), closes [#11](https://github.com/werkrbee/ai-hive/issues/11)


### Documentation

* add the P0 sprint file ([#33](https://github.com/werkrbee/ai-hive/issues/33)) ([b44e997](https://github.com/werkrbee/ai-hive/commit/b44e9976c6534a48b3e5da549c1a5674cb3d0a32)), closes [#32](https://github.com/werkrbee/ai-hive/issues/32)
* **mcp-hive:** target the 2026-07-28 MCP spec ([#35](https://github.com/werkrbee/ai-hive/issues/35)) ([64142ca](https://github.com/werkrbee/ai-hive/commit/64142cac3362d5440be015df8d35f5680bdbb3e3)), closes [#8](https://github.com/werkrbee/ai-hive/issues/8)
* **workflows-hive:** add the hive and its design note ([#36](https://github.com/werkrbee/ai-hive/issues/36)) ([82ecb94](https://github.com/werkrbee/ai-hive/commit/82ecb948592d64ee2e96e47541523e63f03a3447)), closes [#10](https://github.com/werkrbee/ai-hive/issues/10)

## [0.1.1](https://github.com/werkrbee/ai-hive/compare/v0.1.0...v0.1.1) (2026-10-07)


### Bug fixes

* **plugins-hive:** update installer help and error text for the monorepo ([#30](https://github.com/werkrbee/ai-hive/issues/30)) ([0a2b1b3](https://github.com/werkrbee/ai-hive/commit/0a2b1b33c293c97cf1344d88b7b939d7911dfc2d)), closes [#29](https://github.com/werkrbee/ai-hive/issues/29)


### Documentation

* describe monorepo setup in README and close out Sprint 0 checklist ([#26](https://github.com/werkrbee/ai-hive/issues/26)) ([06dce9b](https://github.com/werkrbee/ai-hive/commit/06dce9b0b96c10685d461e5d2f7b3c00a8567759)), closes [#13](https://github.com/werkrbee/ai-hive/issues/13)
* finalize community health files and CODEOWNERS ([#21](https://github.com/werkrbee/ai-hive/issues/21)) ([6c5ce9d](https://github.com/werkrbee/ai-hive/commit/6c5ce9dfabddc9e558334ce138c193d0ff341c4f)), closes [#2](https://github.com/werkrbee/ai-hive/issues/2)
* **hives:** replace submodule wording in plugins-hive and projects-hive ([#25](https://github.com/werkrbee/ai-hive/issues/25)) ([534b8de](https://github.com/werkrbee/ai-hive/commit/534b8de8ca32056e0ab21f873362571b4af83429)), closes [#14](https://github.com/werkrbee/ai-hive/issues/14)
* point every hive link at ai-hive and record archiving the standalone repos ([#28](https://github.com/werkrbee/ai-hive/issues/28)) ([1a51fad](https://github.com/werkrbee/ai-hive/commit/1a51fad1cdb5cae4bb26b382446e835b63435418)), closes [#23](https://github.com/werkrbee/ai-hive/issues/23)
* **skills-hive:** remove the Cursor Remote Rule install option ([#31](https://github.com/werkrbee/ai-hive/issues/31)) ([e31f18a](https://github.com/werkrbee/ai-hive/commit/e31f18a5b33d371ebd4b97866f939ad346e22ca7)), closes [#27](https://github.com/werkrbee/ai-hive/issues/27)


### CI

* parse PowerShell installers with the PowerShell parser ([#24](https://github.com/werkrbee/ai-hive/issues/24)) ([2b25c92](https://github.com/werkrbee/ai-hive/commit/2b25c924430ace6abf2b3075cde202bb0fa68a41)), closes [#16](https://github.com/werkrbee/ai-hive/issues/16)

## 0.1.0 (2026-10-07)


### Refactoring

* consolidate hives into monorepo ([#15](https://github.com/werkrbee/ai-hive/issues/15)) ([65f91bf](https://github.com/werkrbee/ai-hive/commit/65f91bfef8b6ff6042a2889f3adc7f288067fe25)), closes [#1](https://github.com/werkrbee/ai-hive/issues/1)


### CI

* add release-please for SemVer tags, changelog, and GitHub Releases ([#18](https://github.com/werkrbee/ai-hive/issues/18)) ([05ba579](https://github.com/werkrbee/ai-hive/commit/05ba5791bae1a49a6ad03c4d0161032aebe7057b)), closes [#5](https://github.com/werkrbee/ai-hive/issues/5)
* run real installer checks and fail on empty artifact sets ([#17](https://github.com/werkrbee/ai-hive/issues/17)) ([cd2d7f6](https://github.com/werkrbee/ai-hive/commit/cd2d7f68bf0bf3a33b244aa0bab732225636832c))
