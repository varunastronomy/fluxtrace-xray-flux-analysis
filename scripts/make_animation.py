"""Create the synthetic FluxTrace documentation animation."""
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.animation import FuncAnimation, PillowWriter


def main():
    energy = np.geomspace(.1, 50, 50)
    disc = 12 * np.exp(-energy / 1.3) * energy**.4
    tail = 2.5 * energy**-.8 * np.exp(-energy / 25)
    total = disc + tail
    cumulative = np.cumsum((total[1:] + total[:-1]) * np.diff(energy) / 2)
    cumulative = np.insert(cumulative, 0, 0)
    fig, (left, right) = plt.subplots(1, 2, figsize=(9, 4.5), facecolor="#061225")
    for ax in (left, right): ax.set_facecolor("#091a31"); ax.tick_params(colors="white")
    left.loglog(energy, disc, color="#33d6c5", label="Component 1"); left.loglog(energy, tail, color="#b47cff", label="Component 2")
    marker, = left.plot([], [], color="#ffbd59", lw=2); trace, = right.plot([], [], color="#58dcff", lw=2)
    left.set(xlabel="Energy (keV)", ylabel="Synthetic model"); left.legend(frameon=False, labelcolor="white")
    right.set(xlabel="Upper integration energy (keV)", ylabel="Integrated synthetic flux", xscale="log")
    fig.suptitle("Synthetic flux-integration workflow — not observational data", color="white"); fig.tight_layout()
    def update(frame):
        stop = max(2, frame + 2)
        marker.set_data([energy[stop-1], energy[stop-1]], [max(total.min(), 1e-3), total.max()])
        trace.set_data(energy[:stop], cumulative[:stop]); right.relim(); right.autoscale_view()
        return marker, trace
    anim = FuncAnimation(fig, update, frames=energy.size - 1, interval=65)
    anim.save(Path(__file__).resolve().parents[1] / "assets/fluxtrace-workflow.gif", writer=PillowWriter(fps=12), dpi=70)
    plt.close(fig)


if __name__ == "__main__": main()
