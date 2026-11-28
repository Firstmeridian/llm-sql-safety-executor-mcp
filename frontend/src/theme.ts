import {applyDocumentTheme, applyHostStyleVariables, type McpUiHostContext} from '@modelcontextprotocol/ext-apps';

type Palette = {text: string; muted: string; border: string; panel: string; accent: string};

export class ViewerTheme {
  private readonly variables = new Set<string>();

  apply(context: McpUiHostContext | undefined) {
    const root = document.documentElement;
    if (context?.theme) applyDocumentTheme(context.theme);
    else {
      root.removeAttribute('data-theme');
      root.style.removeProperty('color-scheme');
    }

    const variables = context?.styles?.variables;
    for (const name of this.variables) {
      if (!variables || !Object.prototype.hasOwnProperty.call(variables, name)) root.style.removeProperty(name);
    }
    this.variables.clear();
    if (!variables) return;
    applyHostStyleVariables(variables);
    for (const name of Object.keys(variables)) this.variables.add(name);
  }

  chartPalette(canvas: HTMLCanvasElement): Palette {
    // These properties in style.css resolve light-dark() and system colors
    // for use in Chart.js, where CSS custom properties are unavailable.
    const style = getComputedStyle(canvas);
    return {
      text: style.color,
      muted: style.textDecorationColor,
      border: style.borderTopColor,
      panel: style.backgroundColor,
      accent: style.outlineColor,
    };
  }
}
