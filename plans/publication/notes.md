# What the publication proof established

[Investigation #195](https://github.com/Rakurai/optimus/issues/195#issuecomment-7855349153) used disposable repositories and counted submissions independently. Simultaneous requests for the same version produced one advance. Replaying one request from two processes submitted once.

Use the project’s `refs/heads/main`. A new project may already have a marker commit without an accepted revision. First acceptance must check both the actual starting tip and the absence of an accepted result. Keep the selected candidate tree alive in the execution history. A receipt in Main’s first-parent history can identify an advance even after a newer revision, but cannot distinguish an unfinished request from one never received. Keep the pre-publication operation and any platform receipt in the [execution history](https://github.com/Rakurai/optimus/issues/169). A conflicting request or externally rewritten publication history needs explicit resolution.

When Main is checked out, test both trees for overwrite conflicts before submission and again before publication. Include ignored files. A two-tree Git dry run alone missed one such collision. Preserve unrelated work. Advancing a ref and refreshing a working tree are separate steps. If an edit prevents refresh after the guarded advance, preserve the edit, identify the published commit and report the remaining checkout conflict. Never run the job again to refresh a checkout.

The proof did not exercise the installed execution producer, real media or distributed coordination. Integration still needs the actual retained candidate and the publication receipt after a fresh checkout.
