# Power Flow Simulator

An interactive electrical network modeling and simulation tool
developed using Python, pandapower, HTML, CSS, and JavaScript.

## Overview

Power Flow Simulator allows users to create electrical network
diagrams through a graphical interface and perform power flow
calculations using the pandapower library.

The project aims to provide an intuitive environment for
building, analyzing, and visualizing electrical power systems.

## Features

- Interactive electrical network editor
- Drag-and-drop component positioning
- Electrical connections between components
- Editable electrical parameters
- Power flow calculations using pandapower
- Interactive visualization of simulation results
- JSON import and export

### Supported Components

- Generators
- External Grids
- Busbars
- Circuit Breakers
- Transformers
- Lines and Cables
- Electrical Loads

## Technologies

- Python
- pandapower
- HTML
- CSS
- JavaScript
- SVG

## Installation

Clone the repository:

```bash
git clone https://github.com/claudiobarriera/power-flow-simulator.git
```

Install the required Python library:

```bash
pip install pandapower
```

## Usage

Start the backend server:

```bash
python PowerFlowBackend.py
```

Open your browser and navigate to:

http://127.0.0.1:8765

Create an electrical network and click
**Run Power Flow** to execute the calculation.


## Project Status

Under active development.

The application is currently a prototype intended
for learning, experimentation, and further development.
