import { EXAMPLES, exampleFile } from "../examples.js";
import { addFiles } from "../lib/uploads.js";
import Icon from "./Icon.jsx";

export default function ExampleFiles() {
  return (
    <section className="examples" aria-labelledby="examples-title">
      <h2 id="examples-title">Try an example</h2>
      <p className="quiet">No file at hand? Send one of these.</p>
      <ul>
        {EXAMPLES.map((example) => (
          <li key={example.file}>
            <button
              type="button"
              className="example"
              onClick={() => addFiles([exampleFile(example)], example.carrier)}
            >
              <span>
                <strong>{example.title}</strong>
                <span className="quiet">{example.detail}</span>
                <span className="example-from">From {example.carrier.name}</span>
              </span>
              <Icon name="arrow" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
