"use strict";

const vscode = require("vscode");
const fs = require("fs");
const os = require("os");
const path = require("path");

function activate(context) {
  const disposable = vscode.commands.registerCommand(
    "screenParser.sendCurrentFile",
    () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor) {
        vscode.window.showErrorMessage(
          "Screen Parser: No active editor open."
        );
        return;
      }

      const doc = editor.document;
      const snapshot = {
        fileName: path.basename(doc.fileName || "Untitled"),
        languageId: doc.languageId || "",
        isDirty: Boolean(doc.isDirty),
        timestamp: new Date().toISOString(),
        text: doc.getText(),
      };

      const targetDir = path.join(os.tmpdir(), "screen_code_parser");
      const targetFile = path.join(targetDir, "vscode_snapshot.json");
      const tempFile = targetFile + ".tmp";

      try {
        fs.mkdirSync(targetDir, { recursive: true });
        fs.writeFileSync(tempFile, JSON.stringify(snapshot), "utf8");
        fs.renameSync(tempFile, targetFile);
        vscode.window.showInformationMessage(
          `Screen Parser: Sent ${snapshot.fileName} (${snapshot.languageId || "unknown"}).`
        );
      } catch (err) {
        vscode.window.showErrorMessage(
          `Screen Parser: Failed to write snapshot: ${err.message || err}`
        );
      }
    }
  );

  context.subscriptions.push(disposable);
}

function deactivate() {}

module.exports = { activate, deactivate };
